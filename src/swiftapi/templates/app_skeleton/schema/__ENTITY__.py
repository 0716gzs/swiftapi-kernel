"""契约层：Create / Update / Out 三套，不复用。"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import StringConstraints

from swiftapi.core.validation.base import OutModel, StrictModel

Name = Annotated[str, StringConstraints(min_length=1, max_length=120)]
Description = Annotated[str, StringConstraints(max_length=500)]


class __ENTITY_CLASS__Create(StrictModel):
    name: Name
    description: Description | None = None
    is_active: bool = True


class __ENTITY_CLASS__Update(StrictModel):
    name: Name | None = None
    description: Description | None = None
    is_active: bool | None = None


class __ENTITY_CLASS__Out(OutModel):
    id: UUID
    name: str
    description: str | None = None
    is_active: bool
    created_at: datetime
