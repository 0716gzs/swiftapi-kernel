"""消费者封装：自动注入 session + 幂等去重（不重复处理同一事件）。"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from tests.conftest import database_url

from swiftapi.config.settings import Settings
from swiftapi.core.db.engine import Database, create_database
from swiftapi.core.messaging.base import EventEnvelope
from swiftapi.core.messaging.consumer import Consumer
from swiftapi.core.messaging.inprocess import InProcessBus
from swiftapi.core.messaging.outbox import OutboxMessage  # noqa: F401 - 注册表
from swiftapi.db import BaseModel
from swiftapi.modules.users.model.user import User  # noqa: F401 - 注册表


@pytest.fixture()
async def database(tmp_path: Path) -> AsyncIterator[Database]:
    settings = Settings(
        app={"env": "test"},
        database={"url": database_url(tmp_path, "consumer")},
        docs={"enabled": False},
        observability={"log_level": "ERROR", "log_format": "console"},
    )
    db = create_database(settings)
    async with db.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.drop_all)
        await connection.run_sync(BaseModel.metadata.create_all)
    yield db
    await db.aclose()


async def test_consumer_dispatches_once(database: Database) -> None:
    bus = InProcessBus()
    consumer = Consumer(bus, database.session_factory, group="audit")
    seen: list[uuid.UUID] = []

    @consumer.on("thing.created")
    async def handle(session, envelope: EventEnvelope) -> None:
        seen.append(envelope.event_id)

    envelope = EventEnvelope(event_type="thing.created", payload={"id": "1"})
    await bus.publish(envelope)
    await bus.publish(envelope)  # 重复投递

    assert seen == [envelope.event_id], "同一事件只处理一次"


async def test_consumer_can_opt_out_of_idempotency(database: Database) -> None:
    bus = InProcessBus()
    consumer = Consumer(bus, database.session_factory, idempotent=False)
    seen: list[uuid.UUID] = []

    @consumer.on("thing.created")
    async def handle(session, envelope: EventEnvelope) -> None:
        seen.append(envelope.event_id)

    envelope = EventEnvelope(event_type="thing.created", payload={})
    await bus.publish(envelope)
    await bus.publish(envelope)
    assert len(seen) == 2


async def test_consumer_unknown_event_ignored(database: Database) -> None:
    bus = InProcessBus()
    consumer = Consumer(bus, database.session_factory)

    @consumer.on("known")
    async def handle(session, envelope: EventEnvelope) -> None:  # pragma: no cover
        raise AssertionError("不应被调用")

    await bus.publish(EventEnvelope(event_type="unknown", payload={}))
    assert True
