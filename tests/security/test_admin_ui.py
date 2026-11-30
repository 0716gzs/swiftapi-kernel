"""后台页面：监控/日志/审计/账号 + 会话篡改 + 动态模型浏览。"""

from __future__ import annotations

import httpx
import pytest

from swiftapi.app.factory import build_app
from swiftapi.core.admin.registry import AdminModel
from tests.security.test_admin_login import (
    ADMIN_PATH,
    Note,
    NoteForm,
    Tag,
    TagForm,
    _csrf,
    _login,
    _seed,
    _settings,
)


@pytest.fixture()
async def app(tmp_path):
    application = build_app(_settings(tmp_path), include_builtin_modules=False)
    registry = application.state.admin_registry
    registry.register(AdminModel(slug="notes", model=Note, form_schema=NoteForm, title="便签"))
    registry.register(
        AdminModel(slug="tags", model=Tag, form_schema=TagForm, list_fields=("code",), title="标签")
    )
    application.state.tenant_catalog.register("beta")
    await _seed(application)
    yield application


@pytest.fixture()
async def client(app):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t", follow_redirects=False
    ) as instance:
        yield instance


async def test_monitor_page(client: httpx.AsyncClient) -> None:
    await _login(client)
    response = await client.get(f"{ADMIN_PATH}/monitor")
    assert response.status_code == 200
    assert "数据库" in response.text or "database" in response.text.lower()


async def test_logs_page(client: httpx.AsyncClient) -> None:
    await _login(client)
    response = await client.get(f"{ADMIN_PATH}/logs")
    assert response.status_code == 200


async def test_audit_page_lists_login_event(client: httpx.AsyncClient) -> None:
    await _login(client)
    response = await client.get(f"{ADMIN_PATH}/audit")
    assert response.status_code == 200, response.text[:200]
    assert "login" in response.text


async def test_accounts_page(client: httpx.AsyncClient) -> None:
    await _login(client)
    response = await client.get(f"{ADMIN_PATH}/accounts")
    assert response.status_code == 200
    assert "root" in response.text


async def test_dynamic_model_with_string_pk(client: httpx.AsyncClient) -> None:
    await _login(client)
    listing = await client.get(f"{ADMIN_PATH}/tags")
    assert listing.status_code == 200
    assert "vip" in listing.text

    detail = await client.get(f"{ADMIN_PATH}/tags/vip")
    assert detail.status_code == 200


async def test_list_search_and_pagination(client: httpx.AsyncClient) -> None:
    await _login(client)
    for query in ("?q=acme", "?limit=1&offset=1", "?limit=999"):
        response = await client.get(f"{ADMIN_PATH}/notes{query}")
        assert response.status_code == 200, query


async def test_tampered_session_cookie_is_rejected(client: httpx.AsyncClient) -> None:
    client.cookies.set("swiftapi_admin", "v1.eyJ1aWQiOiJ4In0.bad-signature")
    response = await client.get(f"{ADMIN_PATH}/notes")
    assert response.status_code in {302, 303}, "篡改的会话必须被踢回登录页"
    assert "/login" in response.headers.get("location", "")


async def test_logout_requires_post_with_csrf(client: httpx.AsyncClient) -> None:
    await _login(client)
    page = await client.get(f"{ADMIN_PATH}/notes")
    assert page.status_code == 200
    response = await client.post(f"{ADMIN_PATH}/logout", data={"csrf": _csrf(page.text)})
    assert response.status_code in {302, 303}
    after = await client.get(f"{ADMIN_PATH}/notes")
    assert after.status_code in {302, 303}
