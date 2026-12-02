"""__ENTITY__ 模型（由 swiftapi startapp 生成，按需改名/加字段）。"""

from __future__ import annotations

import uuid
from uuid import UUID

from sqlalchemy.orm import Mapped, mapped_column

from swiftapi.db import BaseModel, ShortText, TimestampMixin, UUIDType


class __ENTITY_CLASS__(BaseModel, TimestampMixin):
    __tablename__ = "__TABLE__"
    __module_schema__ = "__APP__"

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(ShortText(120), index=True)
    description: Mapped[str | None] = mapped_column(ShortText(500), nullable=True)
    is_active: Mapped[bool] = mapped_column(default=True)

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<__ENTITY_CLASS__ {self.name}>"
