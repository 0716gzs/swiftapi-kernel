"""Outbox：同事务写入、中继投递、失败退避、消费幂等（架构文档 §17.6）。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from tests.conftest import database_url

from swiftapi.config.settings import Settings
from swiftapi.core.db.engine import Database, create_database
from swiftapi.core.db.unit_of_work import UnitOfWork
from swiftapi.core.messaging.base import EventEnvelope
from swiftapi.core.messaging.idempotency import ProcessedEvent, mark_processed
from swiftapi.core.messaging.inprocess import InProcessBus
from swiftapi.core.messaging.outbox import PENDING, PUBLISHED, OutboxMessage, add_event
from swiftapi.core.messaging.relay import OutboxRelay
from swiftapi.db import BaseModel


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    return Settings(
        app={"env": "test"},
        database={"url": database_url(tmp_path, "outbox")},
        observability={"log_level": "WARNING", "log_format": "console"},
        docs={"enabled": False},
    )


@pytest.fixture()
async def database(settings: Settings) -> AsyncIterator[Database]:
    db = create_database(settings)
    async with db.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.drop_all)
        await connection.run_sync(BaseModel.metadata.create_all)
    yield db
    await db.aclose()


async def _outbox_rows(db: Database) -> list[OutboxMessage]:
    async with db.session_factory() as session:
        return list((await session.execute(select(OutboxMessage))).scalars())


async def test_event_written_in_same_transaction(database: Database) -> None:
    uow = UnitOfWork(database.session_factory)
    async with uow:
        await add_event(uow.session, EventEnvelope(event_type="user.created", payload={"id": "1"}))
    rows = await _outbox_rows(database)
    assert len(rows) == 1
    assert rows[0].status == PENDING


async def test_rollback_removes_event(database: Database) -> None:
    uow = UnitOfWork(database.session_factory)
    with pytest.raises(RuntimeError):
        async with uow:
            await add_event(uow.session, EventEnvelope(event_type="user.created", payload={}))
            raise RuntimeError("业务失败")
    assert await _outbox_rows(database) == []


async def test_relay_publishes_and_marks(database: Database) -> None:
    uow = UnitOfWork(database.session_factory)
    async with uow:
        await add_event(uow.session, EventEnvelope(event_type="user.created", payload={"id": "1"}))

    bus = InProcessBus()
    received: list[EventEnvelope] = []

    async def handler(envelope: EventEnvelope) -> None:
        received.append(envelope)

    bus.subscribe("user.created", handler)
    relay = OutboxRelay(database.session_factory, bus)
    result = await relay.run_once()

    assert result.published == 1
    assert [event.payload["id"] for event in received] == ["1"]
    rows = await _outbox_rows(database)
    assert rows[0].status == PUBLISHED
    assert rows[0].published_at is not None


async def test_relay_backs_off_on_failure(database: Database) -> None:
    uow = UnitOfWork(database.session_factory)
    async with uow:
        await add_event(uow.session, EventEnvelope(event_type="user.created", payload={}))

    bus = InProcessBus()

    async def broken(envelope: EventEnvelope) -> None:
        raise ConnectionError("broker down")

    bus.subscribe("user.created", broken)
    relay = OutboxRelay(database.session_factory, bus, base_delay_s=60)
    result = await relay.run_once(now=datetime.now(UTC) + timedelta(seconds=5))

    assert result.failed == 1
    rows = await _outbox_rows(database)
    assert rows[0].attempts == 1
    retry_at = rows[0].next_retry_at
    if retry_at.tzinfo is None:
        retry_at = retry_at.replace(tzinfo=UTC)
    assert retry_at > datetime.now(UTC)

    # 退避期内不会被再次拾取
    assert (await relay.run_once()).published == 0


async def test_relay_dead_letter(database: Database) -> None:
    uow = UnitOfWork(database.session_factory)
    async with uow:
        await add_event(uow.session, EventEnvelope(event_type="user.created", payload={}))

    bus = InProcessBus()

    async def broken(envelope: EventEnvelope) -> None:
        raise ConnectionError("broker down")

    bus.subscribe("user.created", broken)
    relay = OutboxRelay(database.session_factory, bus, max_attempts=1, base_delay_s=0)
    # 显式推进时钟：MySQL DATETIME 只有秒级精度，避免边界抖动
    result = await relay.run_once(now=datetime.now(UTC) + timedelta(seconds=5))
    assert result.dead == 1
    rows = await _outbox_rows(database)
    assert rows[0].status == "dead"


async def test_consumer_idempotency(database: Database) -> None:
    from uuid import uuid4

    fixed = uuid4()
    async with database.session_factory() as session:
        assert await mark_processed(session, fixed, "notifier") is True
        await session.commit()
    async with database.session_factory() as session:
        assert await mark_processed(session, fixed, "notifier") is False
        await session.commit()

    assert ProcessedEvent.__tablename__ == "processed_event"


async def test_two_relays_do_not_publish_same_event_twice(database: Database) -> None:
    """多副本：同一行只能被一个中继 claim（SKIP LOCKED 或租约 CAS）。"""
    uow = UnitOfWork(database.session_factory)
    async with uow:
        for index in range(10):
            await add_event(
                uow.session,
                EventEnvelope(event_type="user.created", payload={"index": index}),
            )

    bus = InProcessBus()
    received: list[str] = []

    async def handler(envelope: EventEnvelope) -> None:
        received.append(str(envelope.event_id))

    bus.subscribe("user.created", handler)
    first = OutboxRelay(database.session_factory, bus, batch_size=100)
    second = OutboxRelay(database.session_factory, bus, batch_size=100)

    results = await asyncio.gather(first.run_once(), second.run_once())
    assert sum(result.published for result in results) == 10
    assert len(received) == 10
    assert len(set(received)) == 10

    rows = await _outbox_rows(database)
    assert all(row.status == PUBLISHED for row in rows)
