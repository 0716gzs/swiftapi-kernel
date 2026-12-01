"""登录提示与节流清理：剩余次数提示（IP 维度）+ 过期行清理。"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from swiftapi.app.factory import build_app
from swiftapi.core.admin.accounts import (
    LoginThrottle,
    hash_ip,
    note_login_failure,
    prune_login_throttle,
)
from tests.security.test_admin_login import Note, NoteForm, Tag, TagForm, _csrf, _seed, _settings  # noqa: F401


def _settings_with_limits(tmp_path, **overrides):
    return _settings(
        tmp_path,
        login_ip_max_attempts=overrides.pop("max_attempts", 5),
        login_ip_window_s=overrides.pop("window_s", 300),
        login_ip_block_s=overrides.pop("block_s", 60),
        **overrides,
    )


@pytest.fixture()
async def client(tmp_path):
    app = build_app(_settings_with_limits(tmp_path), include_builtin_modules=False)
    app.state.tenant_catalog.register("beta")
    await _seed(app)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t", follow_redirects=False
    ) as instance:
        instance.app = app  # type: ignore[attr-defined]
        yield instance


async def test_login_hint_shows_remaining_attempts(client: httpx.AsyncClient) -> None:
    page = await client.get("/admin/login")
    csrf = _csrf(page.text)
    response = await client.post(
        "/admin/login", data={"username": "root", "password": "bad", "csrf": csrf}
    )
    assert response.status_code == 401
    matched = re.search(r"本网络近期失败 (\d+) 次，再失败 (\d+) 次将临时受限", response.text)
    assert matched is not None, "剩余次数提示应出现在登录失败页"
    assert matched.group(1) == "1"
    assert matched.group(2) == "4"


async def test_hint_hidden_when_many_attempts_left(tmp_path) -> None:
    app = build_app(
        _settings(tmp_path, login_ip_max_attempts=100), include_builtin_modules=False
    )
    app.state.tenant_catalog.register("beta")
    await _seed(app)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t", follow_redirects=False
    ) as client:
        page = await client.get("/admin/login")
        response = await client.post(
            "/admin/login",
            data={"username": "root", "password": "bad", "csrf": _csrf(page.text)},
        )
    assert response.status_code == 401
    assert "再失败" not in response.text, "剩余次数多时不应打扰用户"


async def test_prune_removes_only_stale_rows(client: httpx.AsyncClient) -> None:
    app = client.app  # type: ignore[attr-defined]
    now = datetime.now(UTC)
    stale_ip = "10.0.0.1"
    active_ip = "10.0.0.2"

    async with app.state.database.session_factory() as session:
        await note_login_failure(
            session,
            ip_hash=hash_ip(stale_ip, "s"),
            max_attempts=5,
            window_s=300,
            block_s=0,
            now=now - timedelta(days=3),
        )
        await note_login_failure(
            session,
            ip_hash=hash_ip(active_ip, "s"),
            max_attempts=1,
            window_s=300,
            block_s=3600,
            now=now,
        )
        await session.commit()

    async with app.state.database.session_factory() as session:
        removed = await prune_login_throttle(session, older_than_s=86_400, dry_run=True)
        assert removed == 1, "dry-run 只统计"
        await session.rollback()

    async with app.state.database.session_factory() as session:
        removed = await prune_login_throttle(session, older_than_s=86_400)
        await session.commit()
    assert removed == 1

    async with app.state.database.session_factory() as session:
        rows = list((await session.execute(__import__("sqlalchemy").select(LoginThrottle))).scalars())
    assert len(rows) == 1
    assert rows[0].blocked_until is not None, "仍在封禁期的行必须保留"


async def test_pruned_row_does_not_block_login(client: httpx.AsyncClient) -> None:
    """清理后同一 IP 可以重新尝试（不会被陈行永久封锁）。"""
    app = client.app  # type: ignore[attr-defined]
    async with app.state.database.session_factory() as session:
        await note_login_failure(
            session,
            ip_hash=hash_ip("127.0.0.1", "x"),
            max_attempts=1,
            window_s=300,
            block_s=0,
            now=datetime.now(UTC) - timedelta(days=2),
        )
        await session.commit()

    page = await client.get("/admin/login")
    response = await client.post(
        "/admin/login",
        data={"username": "root", "password": "rootpass123", "csrf": _csrf(page.text)},
    )
    assert response.status_code in {302, 303}
