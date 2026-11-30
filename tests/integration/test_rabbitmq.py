"""RabbitMQ 收发 + DLX（需真实 broker）。

    docker run -d --name sw-rabbit -p 5672:5672 rabbitmq:3.13-alpine
    SWIFTAPI_TEST_RABBITMQ_URL=amqp://guest:guest@127.0.0.1:5672/ \
        pytest tests/integration/test_rabbitmq.py -q
"""

from __future__ import annotations

import asyncio
import os
import uuid

import pytest

from swiftapi.core.messaging.base import EventEnvelope
from swiftapi.core.messaging.rabbitmq import RabbitMQBus

URL = os.environ.get("SWIFTAPI_TEST_RABBITMQ_URL")
pytestmark = pytest.mark.skipif(not URL, reason="未设置 SWIFTAPI_TEST_RABBITMQ_URL")


def _group(prefix: str) -> str:
    """每次运行用独立消费组：队列名带 group，避免上一轮残留消息干扰。"""
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


@pytest.fixture()
async def bus():
    assert URL is not None
    instance = RabbitMQBus(URL, exchange="swiftapi.test.events")
    yield instance
    await instance.close()


async def test_publish_consume_ack(bus: RabbitMQBus) -> None:
    received: list[EventEnvelope] = []

    async def handler(envelope: EventEnvelope) -> None:
        received.append(envelope)

    bus.subscribe("thing.created", handler)
    await bus.publish(EventEnvelope(event_type="thing.created", payload={"id": "1"}))

    group = _group("t1")
    processed = await asyncio.wait_for(bus.run_once(group=group, timeout_s=5), timeout=10)
    assert processed == 1
    assert received[0].payload == {"id": "1"}

    # 已 ACK：队列里没有残留
    assert await bus.run_once(group=group, timeout_s=0.5) == 0


async def test_failed_handler_goes_to_dlx(bus: RabbitMQBus) -> None:
    async def broken(envelope: EventEnvelope) -> None:
        raise RuntimeError("downstream failed")

    bus.subscribe("thing.created", broken)
    await bus.publish(EventEnvelope(event_type="thing.created", payload={"id": "2"}))

    with pytest.raises(RuntimeError):
        await bus.run_once(group=_group("t2"), timeout_s=5)

    # nack(requeue=False) → DLX → swiftapi.dead
    for _ in range(20):
        if await bus.dead_letter_count() >= 1:
            break
        await asyncio.sleep(0.1)
    assert await bus.dead_letter_count() >= 1


async def test_multiple_messages_keep_order(bus: RabbitMQBus) -> None:
    seen: list[str] = []

    async def handler(envelope: EventEnvelope) -> None:
        seen.append(str(envelope.payload["id"]))

    bus.subscribe("thing.created", handler)
    for index in range(3):
        await bus.publish(EventEnvelope(event_type="thing.created", payload={"id": index}))

    group = _group("t3")
    for _ in range(3):
        await bus.run_once(group=group, timeout_s=5)

    assert seen == ["0", "1", "2"]
