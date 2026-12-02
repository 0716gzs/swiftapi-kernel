"""用户契约：Create / Update / Out 三套，不复用。"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import Field, StringConstraints

from swiftapi.core.validation.base import OutModel, StrictModel

Username = Annotated[
    str, StringConstraints(min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9_]+$")
]
Password = Annotated[str, StringConstraints(min_length=8, max_length=128)]
Nickname = Annotated[str, StringConstraints(max_length=64)]
Email = Annotated[str, StringConstraints(max_length=128)]


class UserCreate(StrictModel):
    username: Username
    password: Password
    nickname: Nickname | None = None
    email: Email | None = None
    is_superuser: bool = False


class UserUpdate(StrictModel):
    nickname: Nickname | None = None
    email: Email | None = None
    is_active: bool | None = None


class UserOut(OutModel):
    id: UUID
    username: str
    nickname: str | None = None
    email: str | None = None
    is_active: bool
    is_superuser: bool
    created_at: datetime


class UserFilter(StrictModel):
    username: str | None = Field(default=None, max_length=64)
    is_active: bool | None = None
