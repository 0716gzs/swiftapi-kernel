"""审计哈希链：改动或删除任意一行都能被发现。"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from sqlalchemy import delete, select, update

from swiftapi.config.settings import Settings
from swiftapi.core.admin.audit import AdminAudit, record, verify_chain
from swiftapi.core.db.engine import create_database
from swiftapi.db import BaseModel


@pytest.fixture()
async def database(tmp_path: Path):
    settings = Settings(
        app={"env": "test"},
        database={"url": f"sqlite+aiosqlite:///{tmp_path}/audit.db"},
        docs={"enabled": False},
        observability={"log_level": "ERROR", "log_format": "json", "log_console": False},
    )
    db = create_database(settings)
    async with db.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.drop_all)
        await connection.run_sync(BaseModel.metadata.create_all)
    yield db
    await db.aclose()


async def _seed(database, count: int = 3) -> list[str]:
    async with database.session_factory() as session:
        for index in range(count):
            await record(
                session,
                actor_id="admin-1",
                action="update",
                model="user",
                object_id=f"obj-{index}",
                changes={"name": {"before": "a", "after": f"b{index}"}},
            )
        await session.commit()
        # record() 内部生成 id，必须从库里读回来（不能自己再造一个）
        return [
            str(value)
            for value in (
                await session.execute(select(AdminAudit.id).order_by(AdminAudit.seq))
            ).scalars()
        ]


async def test_chain_is_valid_after_appends(database) -> None:
    await _seed(database, 3)
    async with database.session_factory() as session:
        result = await verify_chain(session)
    assert result.ok is True
    assert result.checked == 3


async def test_tampering_is_detected(database) -> None:
    ids = await _seed(database, 3)
    async with database.session_factory() as session:
        await session.execute(
            update(AdminAudit)
            .where(AdminAudit.id == uuid.UUID(ids[1]))
            .values(changes={"name": {"before": "a", "after": "HACKED"}})
        )
        await session.commit()

    async with database.session_factory() as session:
        result = await verify_chain(session)
    assert result.ok is False
    assert result.broken_at == ids[1]


async def test_deletion_is_detected(database) -> None:
    ids = await _seed(database, 3)
    async with database.session_factory() as session:
        await session.execute(delete(AdminAudit).where(AdminAudit.id == uuid.UUID(ids[1])))
        await session.commit()

    async with database.session_factory() as session:
        result = await verify_chain(session)
    assert result.ok is False
    assert result.broken_at == ids[2], "删中间行后，下一行的 prev_hash 对不上"


async def test_logs_are_shipped_for_external_sink(tmp_path: Path) -> None:
    """审计同时写结构化日志：外部管道是防 DBA 改库的边界。"""
    import logging

    from swiftapi.core.observability.logging import configure_logging

    settings = Settings(
        app={"env": "test"},
        database={"url": f"sqlite+aiosqlite:///{tmp_path}/sink.db"},
        docs={"enabled": False},
        observability={
            "log_level": "INFO",
            "log_format": "json",
            "log_to_file": True,
            "log_dir": str(tmp_path / "logs"),
            "log_console": False,
        },
    )
    root = logging.getLogger()
    saved = list(root.handlers)
    saved_level = root.level
    configure_logging(settings)
    try:
        db = create_database(settings)
        try:
            async with db.engine.begin() as connection:
                await connection.run_sync(BaseModel.metadata.drop_all)
                await connection.run_sync(BaseModel.metadata.create_all)
            await _seed(db, 1)
        finally:
            await db.aclose()
        for handler in root.handlers:
            handler.flush()
        text = (tmp_path / "logs" / "app.log").read_text(encoding="utf-8")
    finally:
        for handler in list(root.handlers):
            handler.close()
            root.removeHandler(handler)
        for handler in saved:
            root.addHandler(handler)
        root.setLevel(saved_level)

    assert "audit.write" in text
