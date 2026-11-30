"""事件消费者：把工单事件落到审计表（演示 Outbox → 消费 → 落库闭环）。"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import async_sessionmaker

from examples.helpdesk.models import TicketAudit
from swiftapi.core.messaging.base import EventEnvelope, MessageBus


def register_consumer(
    bus: MessageBus, session_factory: async_sessionmaker[Any]
) -> list[str]:
    async def _audit(envelope: EventEnvelope) -> None:
        async with session_factory() as session:
            session.add(
                TicketAudit(
                    event_type=envelope.event_type,
                    ticket_id=str(envelope.payload.get("ticket_id", "")),
                    tenant_id=envelope.tenant_id,
                    payload=dict(envelope.payload),
                )
            )
            await session.commit()

    topics = [
        "helpdesk.ticket.created",
        "helpdesk.ticket.closed",
        "helpdesk.comment.added",
    ]
    for topic in topics:
        bus.subscribe(topic, _audit)  # type: ignore[attr-defined]
    return topics


def parse_uuid(value: str) -> UUID | None:
    try:
        return UUID(value)
    except ValueError:
        return None
