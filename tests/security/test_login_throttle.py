"""登录节流：按 IP 封锁、成功重置、统一失败文案（防账号枚举）。"""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy import select

from swiftapi.app.factory import build_app
from swiftapi.core.admin.accounts import AdminStatus, AdminUser
from tests.security.test_admin_login import Note, NoteForm, Tag, TagForm, _csrf, _seed, _settings  # noqa: F401 - 注册模型


def _throttle_settings(tmp_path, **admin):
    config = {
        "enabled": True,
        "ip_allowlist": [],
        "login_max_attempts": 100,  # 关掉账号锁定，单独验证 IP 节流
        "lockout_s": 0,
        "login_ip_max_attempts": 3,
        "login_ip_window_s": 300,
        "login_ip_block_s": 60,
    }
    config.update(admin)
    return _settings(tmp_path, **config)


@pytest.fixture()
async def client(tmp_path):
    app = build_app(_throttle_settings(tmp_path), include_builtin_modules=False)
    app.state.tenant_catalog.register("beta")
    await _seed(app)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t", follow_redirects=False
    ) as instance:
        instance.app = app  # type: ignore[attr-defined]
        yield instance


async def _attempt(client: httpx.AsyncClient, password: str):
    page = await client.get("/admin/login")
    return await client.post(
        "/admin/login",
        data={"username": "root", "password": password, "csrf": _csrf(page.text)},
    )


async def test_ip_is_blocked_after_repeated_failures(client: httpx.AsyncClient) -> None:
    for _ in range(3):
        response = await _attempt(client, "wrong-pass")
        assert response.status_code == 401

    # 即使口令正确，也必须先等封锁结束
    blocked = await _attempt(client, "rootpass123")
    assert blocked.status_code == 429
    assert blocked.headers.get("retry-after") == "60"
    assert "尝试次数过多" in blocked.text


async def test_success_resets_ip_counter(client: httpx.AsyncClient) -> None:
    assert (await _attempt(client, "wrong")).status_code == 401
    assert (await _attempt(client, "wrong")).status_code == 401
    assert (await _attempt(client, "rootpass123")).status_code in {302, 303}
    client.cookies.clear()  # 已登录状态下 /admin/login 会直接 302，先退出

    # 重置后还能继续正常尝试（不会因为前面两次失败而被封）
    for _ in range(2):
        assert (await _attempt(client, "wrong")).status_code == 401


async def test_failure_message_does_not_reveal_account_state(
    client: httpx.AsyncClient, tmp_path
) -> None:
    app = client.app  # type: ignore[attr-defined]
    async with app.state.database.session_factory() as session:
        user = (await session.execute(select(AdminUser))).scalars().first()
        user.status = AdminStatus.DISABLED.value
        await session.commit()

    response = await _attempt(client, "rootpass123")
    assert response.status_code == 401
    assert "用户名或口令不正确" in response.text
    assert "停用" not in response.text, "不能暴露账号已被停用"
