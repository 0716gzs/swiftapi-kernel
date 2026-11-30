"""Transactional Outbox：业务写入与事件写入同一个事务（架构文档 §17.6）。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel as PydanticModel
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from swiftapi.core.db.types import JSONType, ShortText, TZDateTime, UUIDType
from swiftapi.core.messaging.base import EventEnvelope
from swiftapi.db import BaseModel

PENDING = "pending"
PUBLISHED = "published"
DEAD = "dead"


class OutboxMessage(BaseModel):
    __tablename__ = "outbox"
    __module_schema__ = "platform"

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True)
    event_type: Mapped[str] = mapped_column(ShortText(128), index=True)
    event_version: Mapped[int] = mapped_column(default=1)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONType)
    status: Mapped[str] = mapped_column(ShortText(16), default=PENDING, index=True)
    attempts: Mapped[int] = mapped_column(default=0)
    next_retry_at: Mapped[datetime] = mapped_column(
        TZDateTime,
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        TZDateTime, server_default=func.now(), nullable=False
    )
    published_at: Mapped[datetime | None] = mapped_column(TZDateTime, default=None)


def event_envelope(
    event_type: str,
    payload: PydanticModel | dict[str, Any],
    *,
    tenant_id: UUID | None = None,
    trace_id: str | None = None,
) -> EventEnvelope:
    return EventEnvelope(
        event_type=event_type,
        payload=payload.model_dump(mode="json") if isinstance(payload, PydanticModel) else dict(payload),
        tenant_id=tenant_id,
        trace_id=trace_id,
    )


async def emit(
    session: AsyncSession,
    event_type: str,
    payload: PydanticModel | dict[str, Any],
    *,
    tenant_id: UUID | None = None,
    trace_id: str | None = None,
) -> OutboxMessage:
    """一行发事件：`await emit(session, "ticket.created", TicketCreated(...), tenant_id=tid)`。"""
    from swiftapi.core.observability.context import trace_id as current_trace_id

    envelope = event_envelope(
        event_type,
        payload,
        tenant_id=tenant_id,
        trace_id=trace_id or current_trace_id(),
    )
    return await add_event(session, envelope)


def to_outbox_message(envelope: EventEnvelope) -> OutboxMessage:
    return OutboxMessage(
        id=envelope.event_id,
        event_type=envelope.event_type,
        event_version=envelope.event_version,
        payload={**envelope.payload, "_trace_id": envelope.trace_id, "_tenant_id": str(envelope.tenant_id) if envelope.tenant_id else None},
    )


async def add_event(session: AsyncSession, envelope: EventEnvelope) -> OutboxMessage:
    """在调用方的事务里写一条 outbox 记录（不 commit）。"""
    message = to_outbox_message(envelope)
    session.add(message)
    await session.flush()
    return message


__all__ = [
    "DEAD",
    "PENDING",
    "PUBLISHED",
    "OutboxMessage",
    "add_event",
    "emit",
    "event_envelope",
    "to_outbox_message",
]
