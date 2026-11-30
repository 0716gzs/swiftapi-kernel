"""消费者：把"拿 session + 去重 + 调 handler"封装起来（DX G4）。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from swiftapi.core.messaging.base import EventEnvelope, MessageBus
from swiftapi.core.messaging.idempotency import mark_processed

Handler = Callable[[AsyncSession, EventEnvelope], Awaitable[None]]


class Consumer:
    """用法：

        consumer = Consumer(bus, database.session_factory, group="audit")
        consumer.on("ticket.created", handle_created)
        await consumer.run_once()
    """

    def __init__(
        self,
        bus: MessageBus,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        group: str = "consumer",
        idempotent: bool = True,
    ) -> None:
        self.bus = bus
        self.session_factory = session_factory
        self.group = group
        self.idempotent = idempotent
        self._handlers: dict[str, list[Handler]] = {}

    def on(self, event_type: str) -> Callable[[Handler], Handler]:
        def decorator(handler: Handler) -> Handler:
            self._handlers.setdefault(event_type, []).append(handler)
            self.bus.subscribe(event_type, self._dispatch)  # type: ignore[attr-defined]
            return handler

        return decorator

    async def _dispatch(self, envelope: EventEnvelope) -> None:
        async with self.session_factory() as session:
            if self.idempotent:
                first = await mark_processed(session, envelope.event_id, self.group)
                if not first:
                    await session.rollback()
                    return
            for handler in self._handlers.get(envelope.event_type, ()):
                await handler(session, envelope)
            await session.commit()


__all__ = ["Consumer", "Handler"]
