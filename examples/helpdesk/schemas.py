"""工单契约。"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import Field, StringConstraints

from swiftapi.core.validation.base import OutModel, StrictModel

Subject = Annotated[str, StringConstraints(min_length=3, max_length=120)]
Body = Annotated[str, StringConstraints(min_length=1, max_length=5000)]


class TicketCreate(StrictModel):
    subject: Subject
    body: Body
    priority: int = Field(default=2, ge=1, le=5)


class TicketUpdate(StrictModel):
    subject: Subject | None = None
    priority: int | None = Field(default=None, ge=1, le=5)


class TicketOut(OutModel):
    id: UUID
    subject: str
    status: str
    priority: int
    version: int
    created_at: datetime


class CommentCreate(StrictModel):
    body: Body


class CommentUpdate(StrictModel):
    """后台编辑用的契约：只允许改评论正文。"""

    body: Body


class CommentOut(OutModel):
    id: UUID
    ticket_id: UUID
    body: str
    created_at: datetime
