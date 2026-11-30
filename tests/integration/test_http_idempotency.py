"""HTTP 幂等：指纹、重放、冲突、同事务写入（架构文档 §10.4）。"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from swiftapi.config.settings import Settings
from swiftapi.core.db.engine import Database, create_database
from swiftapi.core.db.unit_of_work import UnitOfWork
from swiftapi.core.errors.base import Conflict
from swiftapi.core.http.idempotency import (
    HEADER,
    IdempotencyKey,
    hash_payload,
    load_replay,
    remember,
    replay_response,
)
from swiftapi.db import BaseModel


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    return Settings(
        app={"env": "test"},
        database={"url": f"sqlite+aiosqlite:///{tmp_path}/idem.db"},
        docs={"enabled": False},
        observability={"log_level": "ERROR", "log_format": "console"},
    )


@pytest.fixture()
async def database(settings: Settings) -> AsyncIterator[Database]:
    db = create_database(settings)
    async with db.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.drop_all)
        await connection.run_sync(BaseModel.metadata.create_all)
    yield db
    await db.aclose()


def test_header_name_is_stable() -> None:
    assert HEADER == "idempotency-key"


def test_hash_is_canonical() -> None:
    assert hash_payload({"a": 1, "b": 2}) == hash_payload({"b": 2, "a": 1})
    assert hash_payload({"a": 1}) != hash_payload({"a": 2})
    assert len(hash_payload(None)) == 64


async def test_remember_then_replay(database: Database) -> None:
    tenant = uuid.uuid4()
    fingerprint = hash_payload({"name": "x"})

    async with database.session_factory() as session:
        assert await load_replay(
            session, tenant_id=tenant, key="k1", endpoint="POST /orders", request_hash=fingerprint
        ) is None
        await remember(
            session,
            tenant_id=tenant,
            key="k1",
            endpoint="POST /orders",
            request_hash=fingerprint,
            status_code=201,
            body={"id": "1"},
        )
        await session.commit()

    async with database.session_factory() as session:
        record = await load_replay(
            session, tenant_id=tenant, key="k1", endpoint="POST /orders", request_hash=fingerprint
        )
    assert isinstance(record, IdempotencyKey)
    assert record.status_code == 201
    assert record.response_body == {"id": "1"}


async def test_same_key_different_body_conflicts(database: Database) -> None:
    tenant = uuid.uuid4()
    async with database.session_factory() as session:
        await remember(
            session,
            tenant_id=tenant,
            key="k1",
            endpoint="POST /orders",
            request_hash=hash_payload({"name": "a"}),
            status_code=201,
            body={"id": "1"},
        )
        await session.commit()

    async with database.session_factory() as session:
        with pytest.raises(Conflict) as exc:
            await load_replay(
                session,
                tenant_id=tenant,
                key="k1",
                endpoint="POST /orders",
                request_hash=hash_payload({"name": "b"}),
            )
    assert exc.value.code == "IDEMPOTENCY_KEY_REUSED"


async def test_replay_response_carries_header(database: Database) -> None:
    tenant = uuid.uuid4()
    async with database.session_factory() as session:
        await remember(
            session,
            tenant_id=tenant,
            key="k1",
            endpoint="POST /orders",
            request_hash=hash_payload({"name": "a"}),
            status_code=201,
            body={"id": "1"},
        )
        await session.commit()
        record = await load_replay(
            session,
            tenant_id=tenant,
            key="k1",
            endpoint="POST /orders",
            request_hash=hash_payload({"name": "a"}),
        )

    response = replay_response(record)  # type: ignore[arg-type]
    assert response.status_code == 201
    assert response.headers["idempotent-replayed"] == "true"


async def test_record_is_transactional(database: Database) -> None:
    """幂等记录必须随业务事务一起回滚。"""
    tenant = uuid.uuid4()
    uow = UnitOfWork(database.session_factory)
    with pytest.raises(RuntimeError):
        async with uow:
            await remember(
                uow.session,
                tenant_id=tenant,
                key="k1",
                endpoint="POST /orders",
                request_hash=hash_payload({"name": "a"}),
                status_code=201,
                body={"id": "1"},
            )
            raise RuntimeError("业务失败")

    async with database.session_factory() as session:
        assert await load_replay(
            session,
            tenant_id=tenant,
            key="k1",
            endpoint="POST /orders",
            request_hash=hash_payload({"name": "a"}),
        ) is None
