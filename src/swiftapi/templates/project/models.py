"""工单领域模型：租户表 + 平台级共享表 + 审计表（三种形态各一个示例）。"""

from __future__ import annotations

import uuid
from enum import StrEnum
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Mapped, mapped_column

from swiftapi.db import (
    BaseModel,
    JSONType,
    LongText,
    ShortText,
    SoftDeleteMixin,
    TenantScopedModel,
    TimestampMixin,
    UUIDType,
    VersionMixin,
)


class TicketStatus(StrEnum):
    OPEN = "open"
    PENDING = "pending"
    CLOSED = "closed"


class Ticket(TenantScopedModel, TimestampMixin, SoftDeleteMixin, VersionMixin):
    __tablename__ = "ticket"
    __module_schema__ = "helpdesk"

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid.uuid4)
    subject: Mapped[str] = mapped_column(ShortText(120), index=True)
    body: Mapped[str] = mapped_column(LongText())
    status: Mapped[str] = mapped_column(ShortText(16), default=TicketStatus.OPEN.value, index=True)
    priority: Mapped[int] = mapped_column(default=2)


class Comment(TenantScopedModel, TimestampMixin):
    __tablename__ = "comment"
    __module_schema__ = "helpdesk"

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid.uuid4)
    ticket_id: Mapped[UUID] = mapped_column(UUIDType, index=True)
    author_id: Mapped[UUID] = mapped_column(UUIDType)
    body: Mapped[str] = mapped_column(LongText())


class Category(BaseModel):
    """平台级共享字典：所有租户共用，因此不继承 TenantScopedModel。"""

    __tablename__ = "category"
    __module_schema__ = "platform"

    code: Mapped[str] = mapped_column(ShortText(32), primary_key=True)
    name: Mapped[str] = mapped_column(ShortText(64))


class TicketAudit(BaseModel, TimestampMixin):
    """事件消费后写入的审计表（平台视角，允许跨租户查询）。"""

    __tablename__ = "ticket_audit"
    __module_schema__ = "platform"
    __allow_tenant_column__ = True

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid.uuid4)
    event_type: Mapped[str] = mapped_column(ShortText(64), index=True)
    ticket_id: Mapped[str] = mapped_column(ShortText(64), index=True)
    tenant_id: Mapped[UUID | None] = mapped_column(UUIDType, nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONType)


# 加载 resources/*/model.py 里注册的模型（迁移能扫到它们）
from __PROJECT__.resources import load_models as _load_resource_models  # noqa: E402

_load_resource_models()
