"""用户表模型（租户表 → TenantScopedModel）。"""

from __future__ import annotations

import uuid
from enum import StrEnum
from uuid import UUID

from sqlalchemy.orm import Mapped, mapped_column

from swiftapi.db import (
    ShortText,
    SoftDeleteMixin,
    TenantScopedModel,
    TimestampMixin,
    UUIDType,
    VersionMixin,
)


class UserStatus(StrEnum):
    ACTIVE = "active"
    DISABLED = "disabled"


class User(TenantScopedModel, TimestampMixin, SoftDeleteMixin, VersionMixin):
    __tablename__ = "user"
    __module_schema__ = "users"

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(ShortText(254), index=True)
    display_name: Mapped[str] = mapped_column(ShortText(64))
    status: Mapped[str] = mapped_column(ShortText(16), default=UserStatus.ACTIVE.value)
    password_hash: Mapped[str] = mapped_column(ShortText(255))


__all__ = ["User", "UserStatus"]
