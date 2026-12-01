"""事件消费：Outbox → 中继 → 订单事件流水。

消费必须幂等：中继是**至少一次**投递，重复事件不能写两条流水。
这里用 `mark_processed`（(event_id, consumer) 唯一）做第一道，
表上的唯一约束做第二道。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import async_sessionmaker

from mall.apps.sales.model.order import OrderEvent
from swiftapi.core.messaging.base import EventEnvelope, MessageBus
from swiftapi.core.messaging.idempotency import mark_processed

CONSUMER = "mall.order-events"

ORDER_TOPICS: tuple[str, ...] = (
    "sales.order.created",
    "sales.order.paid",
    "sales.order.cancelled",
    "sales.order.shipped",
    "sales.order.completed",
)


def register_consumer(
    bus: MessageBus, session_factory: async_sessionmaker[Any]
) -> list[str]:
    async def _persist(envelope: EventEnvelope) -> None:
        async with session_factory() as session:
            if not await mark_processed(session, envelope.event_id, CONSUMER):
                await session.rollback()
                return
            session.add(
                OrderEvent(
                    event_id=envelope.event_id,
                    event_type=envelope.event_type,
                    order_id=str(envelope.payload.get("order_id", "")),
                    tenant_id=envelope.tenant_id,
                    payload=dict(envelope.payload),
                )
            )
            await session.commit()

    for topic in ORDER_TOPICS:
        bus.subscribe(topic, _persist)
    return list(ORDER_TOPICS)


__all__ = ["CONSUMER", "ORDER_TOPICS", "register_consumer"]
