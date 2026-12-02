"""用户表：平台级数据，所有租户共用（不继承 TenantScopedModel）。"""

from __future__ import annotations

import uuid
from uuid import UUID

from sqlalchemy.orm import Mapped, mapped_column

from swiftapi.db import BaseModel, ShortText, TimestampMixin, UUIDType


class User(BaseModel, TimestampMixin):
    __tablename__ = "sys_user"
    __module_schema__ = "admin"

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid.uuid4)
    username: Mapped[str] = mapped_column(ShortText(64), unique=True, index=True)
    hashed_password: Mapped[str] = mapped_column(ShortText(255))
    nickname: Mapped[str | None] = mapped_column(ShortText(64), nullable=True)
    email: Mapped[str | None] = mapped_column(ShortText(128), nullable=True)
    is_active: Mapped[bool] = mapped_column(default=True)
    is_superuser: Mapped[bool] = mapped_column(default=False)

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<User {self.username}>"
