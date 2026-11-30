"""审计并发：seq 唯一 + 撞号重试 + 链校验。"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import select

from swiftapi.config.settings import Settings
from swiftapi.core.admin import audit as audit_module
from swiftapi.core.admin.audit import AdminAudit, record, verify_chain
from swiftapi.core.db.engine import create_database
from swiftapi.db import BaseModel
from tests.conftest import database_url


@pytest.fixture()
async def database(tmp_path: Path):
    settings = Settings(
        app={"env": "test"},
        database={"url": database_url(tmp_path, "audit_c")},
        docs={"enabled": False},
        observability={"log_level": "ERROR", "log_format": "json", "log_console": False},
    )
    db = create_database(settings)
    async with db.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.drop_all)
        await connection.run_sync(BaseModel.metadata.create_all)
    yield db
    await db.aclose()


async def _seqs(database) -> list[int]:
    async with database.session_factory() as session:
        return list((await session.execute(select(AdminAudit.seq).order_by(AdminAudit.seq))).scalars())


async def test_sequential_records_get_monotonic_seq(database) -> None:
    async with database.session_factory() as session:
        for index in range(5):
            await record(
                session,
                actor_id="a",
                action="update",
                model="user",
                object_id=f"o{index}",
                changes={"i": index},
            )
        await session.commit()

    assert await _seqs(database) == [1, 2, 3, 4, 5]
    async with database.session_factory() as session:
        assert (await verify_chain(session)).ok is True


async def test_collision_is_retried(database, monkeypatch: pytest.MonkeyPatch) -> None:
    """模拟两个事务拿到同一个 seq：撞唯一索引后必须重试成功。"""
    original = audit_module._next_seq
    calls = {"n": 0}

    async def flaky(session):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        if calls["n"] == 1:
            return 1  # 第一次故意撞已存在的 seq=1
        return await original(session)

    async with database.session_factory() as session:
        await record(session, actor_id="a", action="update", model="u", object_id="1", changes={})
        await session.commit()

    monkeypatch.setattr(audit_module, "_next_seq", flaky)
    async with database.session_factory() as session:
        await record(session, actor_id="a", action="update", model="u", object_id="2", changes={})
        await session.commit()

    assert await _seqs(database) == [1, 2]
    async with database.session_factory() as session:
        assert (await verify_chain(session)).ok is True


async def test_concurrent_sessions_do_not_duplicate_seq(database) -> None:
    if database.dialect == "sqlite":
        pytest.skip("SQLite 只有单写者；并发验证需 SWIFTAPI_TEST_DATABASE_URL 指向 PG/MySQL")

    async def writer(tag: str, count: int) -> None:
        async with database.session_factory() as session:
            for index in range(count):
                await record(
                    session,
                    actor_id=tag,
                    action="update",
                    model="u",
                    object_id=f"{tag}-{index}",
                    changes={"i": index},
                )
            await session.commit()

    import asyncio

    await asyncio.gather(writer("w1", 5), writer("w2", 5), writer("w3", 5))

    seqs = await _seqs(database)
    assert len(seqs) == 15
    assert len(set(seqs)) == 15, f"seq 重号：{seqs}"
    async with database.session_factory() as session:
        assert (await verify_chain(session)).ok is True
