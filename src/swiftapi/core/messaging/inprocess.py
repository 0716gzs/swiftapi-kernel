"""进程内总线：单模块开发与单测用（生产禁用）。"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Awaitable, Callable

from swiftapi.core.messaging.base import EventEnvelope

Handler = Callable[[EventEnvelope], Awaitable[None]]


class InProcessBus:
    name = "inprocess"

    def __init__(self) -> None:
        self._handlers: dict[str, list[Handler]] = defaultdict(list)

    def subscribe(self, event_type: str, handler: Handler) -> None:
        self._handlers[event_type].append(handler)

    async def publish(self, envelope: EventEnvelope) -> None:
        for handler in self._handlers.get(envelope.event_type, ()):
            await handler(envelope)

    async def close(self) -> None:
        self._handlers.clear()


__all__ = ["Handler", "InProcessBus"]
