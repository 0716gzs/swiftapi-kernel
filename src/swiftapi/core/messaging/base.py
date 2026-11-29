"""事件信封与总线协议（架构文档 §17.6）。

至少一次投递 + 消费幂等 = 效果一次。不承诺 exactly-once。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Protocol
from uuid import UUID, uuid4

from pydantic import Field

from swiftapi.core.validation.base import EventModel


class EventEnvelope(EventModel):
    event_id: UUID = Field(default_factory=uuid4)
    event_type: str = Field(min_length=3, max_length=128)
    event_version: int = Field(default=1, ge=1)
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    trace_id: str | None = None
    tenant_id: UUID | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class MessageBus(Protocol):
    async def publish(self, envelope: EventEnvelope) -> None: ...

    async def close(self) -> None: ...


__all__ = ["EventEnvelope", "MessageBus"]
