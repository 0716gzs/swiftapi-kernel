"""用户契约：Create / Update / Out（互不复用）。"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import Field, StringConstraints

from swiftapi.core.validation.base import StrictModel

Email = Annotated[
    str,
    StringConstraints(strip_whitespace=True, to_lower=True, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"),
]
DisplayName = Annotated[str, StringConstraints(min_length=1, max_length=64)]
Password = Annotated[str, StringConstraints(min_length=8, max_length=128)]


class UserCreate(StrictModel):
    email: Email
    display_name: DisplayName = Field(description="展示名")
    password: Password = Field(description="明文密码，落库前哈希")


class UserUpdate(StrictModel):
    display_name: DisplayName | None = None
    status: str | None = Field(default=None, pattern="^(active|disabled)$")


class UserOut(StrictModel):
    id: UUID
    email: str
    display_name: str
    status: str
    created_at: datetime


__all__ = ["UserCreate", "UserOut", "UserUpdate"]
