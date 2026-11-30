"""消息编解码与总线工厂（不依赖 broker）。"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from swiftapi.config.settings import Settings
from swiftapi.core.messaging.base import EventEnvelope
from swiftapi.core.messaging.factory import create_bus
from swiftapi.core.messaging.inprocess import InProcessBus
from swiftapi.core.messaging.rabbitmq import _decode as rabbit_decode
from swiftapi.core.messaging.rabbitmq import _encode as rabbit_encode
from swiftapi.core.messaging.streams import _decode as stream_decode
from swiftapi.core.messaging.streams import _encode as stream_encode


def _envelope() -> EventEnvelope:
    return EventEnvelope(
        event_type="thing.created",
        payload={"id": "1", "nested": {"a": [1, 2]}},
        tenant_id=uuid4(),
        trace_id="t" * 32,
        occurred_at=datetime.now(UTC),
    )


def test_stream_codec_roundtrip() -> None:
    envelope = _envelope()
    decoded = stream_decode(stream_encode(envelope))
    assert decoded.event_id == envelope.event_id
    assert decoded.payload == envelope.payload
    assert decoded.tenant_id == envelope.tenant_id
    assert decoded.trace_id == envelope.trace_id


def test_stream_codec_handles_empty_optional_fields() -> None:
    envelope = EventEnvelope(event_type="xxx", payload={})
    decoded = stream_decode(stream_encode(envelope))
    assert decoded.trace_id is None
    assert decoded.tenant_id is None


def test_rabbit_codec_roundtrip() -> None:
    envelope = _envelope()
    decoded = rabbit_decode(rabbit_encode(envelope))
    assert decoded.event_id == envelope.event_id
    assert decoded.payload == envelope.payload
    assert decoded.occurred_at == envelope.occurred_at


def test_factory_defaults_to_inprocess() -> None:
    disabled = Settings(app={"env": "test"}, docs={"enabled": False})
    assert isinstance(create_bus(disabled), InProcessBus)

    enabled = Settings(
        app={"env": "test"},
        messaging={"enabled": True, "backend": "inprocess"},
        docs={"enabled": False},
    )
    assert isinstance(create_bus(enabled), InProcessBus)


def test_factory_builds_redis_streams() -> None:
    settings = Settings(
        app={"env": "test"},
        messaging={
            "enabled": True,
            "backend": "redis_streams",
            "url": "redis://127.0.0.1:6399/0",
        },
        docs={"enabled": False},
    )
    bus = create_bus(settings)
    assert bus.name == "redis_streams"


async def test_rabbit_bus_registers_handlers_without_connecting() -> None:
    from swiftapi.core.messaging.rabbitmq import RabbitMQBus

    bus = RabbitMQBus("amqp://guest:guest@127.0.0.1:5672/")
    calls: list[str] = []

    async def handler(envelope: EventEnvelope) -> None:
        calls.append(envelope.event_type)

    bus.subscribe("thing.created", handler)
    assert "thing.created" in bus._handlers
    await bus.close()  # 未连接时是 no-op
    assert calls == []
