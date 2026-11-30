"""会话辅助与引擎工具：副本路由、read-your-writes、超时语句。"""

from __future__ import annotations

import time

import pytest

from swiftapi.config.settings import Settings
from swiftapi.core.db import session as session_module
from swiftapi.core.db.engine import create_database, statement_timeout_sql
from swiftapi.core.db.session import mark_write, needs_primary, read_session, write_guard


@pytest.fixture()
def settings(tmp_path) -> Settings:
    return Settings(
        app={"env": "test"},
        database={"url": f"sqlite+aiosqlite:///{tmp_path}/s.db"},
        docs={"enabled": False},
    )


def test_statement_timeout_per_dialect() -> None:
    pg = Settings(app={"env": "test"}, database={"url": "postgresql+asyncpg://u:p@h/d"})
    my = Settings(app={"env": "test"}, database={"url": "mysql+asyncmy://u:p@h/d"})
    lite = Settings(app={"env": "test"}, database={"url": "sqlite+aiosqlite:///x.db"})
    assert statement_timeout_sql(pg) == "SET statement_timeout = 2000"
    assert statement_timeout_sql(my) == "SET SESSION max_execution_time = 2000"
    assert statement_timeout_sql(lite) is None


def test_read_engine_falls_back_to_primary(settings: Settings) -> None:
    database = create_database(settings)
    assert database.read_engine() is database.engine


async def test_read_session_yields_and_closes(settings: Settings) -> None:
    database = create_database(settings)
    try:
        async for session in read_session(database):
            assert session is not None
    finally:
        await database.aclose()


def test_mark_write_and_expiry(monkeypatch: pytest.MonkeyPatch) -> None:
    session_module._recent_writes.clear()
    mark_write("user-1")
    assert needs_primary("user-1") is True

    # 超过 1s TTL 后自动失效并清理
    real = time.monotonic
    monkeypatch.setattr(time, "monotonic", lambda: real() + 2)
    assert needs_primary("user-1") is False
    assert "user-1" not in session_module._recent_writes


def test_write_guard_marks_key() -> None:
    session_module._recent_writes.clear()
    with write_guard("user-2"):
        pass
    assert needs_primary("user-2") is True
