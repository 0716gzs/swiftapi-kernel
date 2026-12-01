"""内置节流清理任务：启动补一次、停机取消、可关闭。"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select

from swiftapi.app.factory import build_app
from swiftapi.config.settings import Settings
from swiftapi.core.admin.accounts import LoginThrottle, hash_ip, note_login_failure
from swiftapi.db import BaseModel


def _settings(tmp_path: Path, **admin) -> Settings:
    config = {
        "enabled": True,
        "ip_allowlist": [],
        "throttle_prune_enabled": True,
        "throttle_prune_interval_s": 3600,
        "throttle_retention_s": 86400,
    }
    config.update(admin)
    return Settings(
        app={"env": "test"},
        database={"url": f"sqlite+aiosqlite:///{tmp_path}/sched.db"},
        security={"jwt_algorithm": "HS256", "jwt_private_key": "x" * 32, "allow_insecure": True},
        admin=config,
        docs={"enabled": False},
        observability={"log_level": "ERROR", "log_format": "json", "log_console": False},
    )


async def _seed_rows(app) -> None:
    async with app.state.database.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.drop_all)
        await connection.run_sync(BaseModel.metadata.create_all)

    now = datetime.now(UTC)
    async with app.state.database.session_factory() as session:
        await note_login_failure(
            session,
            ip_hash=hash_ip("stale", "s"),
            max_attempts=5,
            window_s=300,
            block_s=0,
            now=now - timedelta(days=3),
        )
        await note_login_failure(
            session,
            ip_hash=hash_ip("active", "s"),
            max_attempts=1,
            window_s=300,
            block_s=3600,
            now=now,
        )
        await session.commit()


async def _rows(app) -> list[LoginThrottle]:
    async with app.state.database.session_factory() as session:
        return list((await session.execute(select(LoginThrottle))).scalars())


async def test_startup_prunes_stale_rows(tmp_path: Path) -> None:
    app = build_app(_settings(tmp_path), include_builtin_modules=False)
    await _seed_rows(app)

    async with app.lifespan_context:
        rows = await _rows(app)
        assert len(rows) == 1, "启动时应清掉陈旧行"
        assert rows[0].blocked_until is not None, "封禁中的行必须保留"

    await app.state.database.aclose()


async def test_task_is_cancelled_on_shutdown(tmp_path: Path) -> None:
    app = build_app(_settings(tmp_path), include_builtin_modules=False)
    await _seed_rows(app)
    before = len(asyncio.all_tasks())

    async with app.lifespan_context:
        assert len(asyncio.all_tasks()) >= before + 1, "应启动清理任务"

    await app.state.database.aclose()
    await asyncio.sleep(0)
    assert len(asyncio.all_tasks()) <= before, "停机后不应残留任务"


async def test_can_be_disabled(tmp_path: Path) -> None:
    app = build_app(
        _settings(tmp_path, throttle_prune_enabled=False), include_builtin_modules=False
    )
    await _seed_rows(app)

    async with app.lifespan_context:
        rows = await _rows(app)
        assert len(rows) == 2, "关闭后不应清理"

    await app.state.database.aclose()
