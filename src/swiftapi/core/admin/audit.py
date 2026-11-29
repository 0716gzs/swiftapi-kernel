"""后台审计：所有写操作留 before/after diff（架构文档 §22.7）。"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from swiftapi.core.db.types import JSONType, ShortText, TZDateTime, UUIDType
from swiftapi.db import BaseModel


class AdminAudit(BaseModel):
    __tablename__ = "admin_audit"
    __module_schema__ = "platform"

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True)
    actor_id: Mapped[str] = mapped_column(ShortText(64), index=True)
    action: Mapped[str] = mapped_column(ShortText(32))
    model: Mapped[str] = mapped_column(ShortText(64), index=True)
    object_id: Mapped[str] = mapped_column(ShortText(64))
    changes: Mapped[dict[str, Any]] = mapped_column(JSONType)
    trace_id: Mapped[str | None] = mapped_column(ShortText(64), default=None)
    created_at: Mapped[datetime] = mapped_column(
        TZDateTime, server_default=func.now(), nullable=False
    )


def diff_changes(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    changes: dict[str, Any] = {}
    for key, new_value in after.items():
        old_value = before.get(key)
        if str(old_value) != str(new_value):
            changes[key] = {"before": old_value, "after": new_value}
    return changes


async def record(
    session: AsyncSession,
    *,
    actor_id: str,
    action: str,
    model: str,
    object_id: str,
    changes: dict[str, Any],
    trace_id: str | None = None,
) -> None:
    from uuid import uuid4

    session.add(
        AdminAudit(
            id=uuid4(),
            actor_id=actor_id,
            action=action,
            model=model,
            object_id=object_id,
            changes=changes,
            trace_id=trace_id,
        )
    )
    await session.flush()


__all__ = ["AdminAudit", "diff_changes", "record"]
