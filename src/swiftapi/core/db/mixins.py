"""可组合的模型 Mixin（架构文档 §17.5.5）。

都是"加列 + 约定"，不含业务逻辑；组合方式：
    class Order(TenantScopedModel, SoftDeleteMixin, VersionMixin): ...
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func
from sqlalchemy.orm import Mapped, mapped_column

from swiftapi.core.db.types import TZDateTime, UUIDType


class TimestampMixin:
    """创建/更新时间：由数据库生成，避免应用时钟漂移导致排序错乱。"""

    created_at: Mapped[datetime] = mapped_column(
        TZDateTime,
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
        index=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        TZDateTime,
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
        onupdate=lambda: datetime.now(UTC),
    )


class SoftDeleteMixin:
    """软删：查询需显式过滤 `deleted_at IS NULL`（由 CRUD 基类统一处理）。"""

    deleted_at: Mapped[datetime | None] = mapped_column(TZDateTime, nullable=True, default=None)


class VersionMixin:
    """乐观锁：更新时 `WHERE id = ? AND version = ?`，影响 0 行即 409。"""

    version: Mapped[int] = mapped_column(nullable=False, default=1, server_default="1")


class AuditMixin:
    """操作人：写入时由 service 填充，禁止从请求体接收。"""

    created_by: Mapped[UUID | None] = mapped_column(UUIDType, nullable=True, default=None)
    updated_by: Mapped[UUID | None] = mapped_column(UUIDType, nullable=True, default=None)
