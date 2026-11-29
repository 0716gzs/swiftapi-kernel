"""Redis Streams 后端：发布 / 消费组 / ACK / 重投（需真实 Redis）。

运行方式：
    redis-server --port 6399 --save '' --appendonly no --daemonize yes
    SWIFTAPI_TEST_REDIS_URL=redis://127.0.0.1:6399/0 pytest tests/integration/test_streams.py
"""

from __future__ import annotations

import asyncio
import os

import pytest

from swiftapi.core.messaging.base import EventEnvelope
from swiftapi.core.messaging.streams import RedisStreamsBus

REDIS_URL = os.environ.get("SWIFTAPI_TEST_REDIS_URL")
pytestmark = pytest.mark.skipif(not REDIS_URL, reason="未设置 SWIFTAPI_TEST_REDIS_URL")


@pytest.fixture()
async def bus():
    assert REDIS_URL is not None
    instance = RedisStreamsBus(REDIS_URL, stream="test:events", group="test", consumer="c1")
    await instance.reset()
    yield instance
    await instance.reset()
    await instance.close()


async def test_publish_and_consume_ack(bus: RedisStreamsBus) -> None:
    received: list[EventEnvelope] = []

    async def handler(envelope: EventEnvelope) -> None:
        received.append(envelope)

    bus.subscribe("user.created", handler)
    await bus.publish(EventEnvelope(event_type="user.created", payload={"id": "1"}))

    processed = await bus.run_once()
    assert processed == 1
    assert received[0].payload == {"id": "1"}

    pending = await bus._client.xpending(bus.stream, bus.group)
    assert pending["pending"] == 0, "处理成功后必须 ACK"


async def test_failed_handler_stays_pending(bus: RedisStreamsBus) -> None:
    async def broken(envelope: EventEnvelope) -> None:
        raise RuntimeError("downstream failed")

    bus.subscribe("user.created", broken)
    await bus.publish(EventEnvelope(event_type="user.created", payload={}))

    with pytest.raises(RuntimeError):
        await bus.run_once()

    pending = await bus._client.xpending(bus.stream, bus.group)
    assert pending["pending"] == 1, "失败不 ACK，留给重投"


async def test_claim_stale_replays(bus: RedisStreamsBus) -> None:
    async def broken(envelope: EventEnvelope) -> None:
        raise RuntimeError("fail once")

    bus.subscribe("user.created", broken)
    await bus.publish(EventEnvelope(event_type="user.created", payload={}))
    with pytest.raises(RuntimeError):
        await bus.run_once()

    bus._handlers.clear()  # 模拟"消费者已修好"
    ok: list[EventEnvelope] = []

    async def fixed(envelope: EventEnvelope) -> None:
        ok.append(envelope)

    bus.subscribe("user.created", fixed)
    await asyncio.sleep(0)
    replayed = await bus.claim_stale(min_idle_ms=0)
    assert replayed == 1
    assert len(ok) == 1
    pending = await bus._client.xpending(bus.stream, bus.group)
    assert pending["pending"] == 0
