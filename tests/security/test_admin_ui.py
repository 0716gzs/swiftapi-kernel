"""后台页面：监控/日志/审计/账号 + 会话篡改 + 动态模型浏览。"""

from __future__ import annotations

import re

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


def _href(html: str, label: str) -> str:
    matched = re.search(rf"href='([^']+)'[^>]*>{re.escape(label)}</a>", html)
    assert matched is not None, f"未找到链接: {label}"
    return matched.group(1)


@pytest.fixture()
async def app(tmp_path):
    application = build_app(_settings(tmp_path), include_builtin_modules=False)
    registry = application.state.admin_registry
    registry.register(AdminModel(slug="notes", model=Note, form_schema=NoteForm, title="便签"))
    registry.register(
        AdminModel(slug="tags", model=Tag, form_schema=TagForm, list_fields=("code",), title="标签")
    )
    registry.register(
        AdminModel(
            slug="notes-compact",
            model=Note,
            form_schema=NoteForm,
            list_fields=("id", "title"),
            title="便签（精简）",
        )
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


async def test_columns_toggle_can_switch_back(client: httpx.AsyncClient) -> None:
    """「显示全部列」→「仅看注册字段」必须能切回来（曾经 cols=all 参数删不掉）。"""
    await _login(client)
    listing = await client.get(f"{ADMIN_PATH}/notes-compact")
    assert listing.status_code == 200
    assert "显示全部列" in listing.text
    assert "tenant_id" not in listing.text

    all_href = _href(listing.text, "显示全部列")
    assert "cols=all" in all_href
    all_view = await client.get(all_href)
    assert all_view.status_code == 200
    assert "tenant_id" in all_view.text, "全部列模式必须包含物理列"

    back_href = _href(all_view.text, "仅看注册字段")
    assert "cols=" not in back_href, f"切换链接不应残留 cols 参数: {back_href}"
    back = await client.get(back_href)
    assert back.status_code == 200
    assert "显示全部列" in back.text
    assert "tenant_id" not in back.text, "切回后应只展示注册字段"


async def test_create_record_from_list_page(client: httpx.AsyncClient) -> None:
    await _login(client)
    listing = await client.get(f"{ADMIN_PATH}/notes")
    assert listing.status_code == 200
    assert _href(listing.text, "＋ 新增").endswith(f"{ADMIN_PATH}/notes?new=1")

    form_page = await client.get(f"{ADMIN_PATH}/notes?new=1")
    assert form_page.status_code == 200
    assert "新增记录" in form_page.text
    response = await client.post(
        f"{ADMIN_PATH}/notes",
        data={"csrf": _csrf(form_page.text), "title": "后台新建便签"},
    )
    assert response.status_code in {302, 303}
    location = response.headers["location"]
    assert location.startswith(f"{ADMIN_PATH}/notes/")

    detail = await client.get(location)
    assert detail.status_code == 200
    assert "后台新建便签" in detail.text

    listing = await client.get(f"{ADMIN_PATH}/notes")
    assert "后台新建便签" in listing.text, "新记录应落在当前租户并在列表可见"

    audit = await client.get(f"{ADMIN_PATH}/audit")
    assert "create" in audit.text


async def test_create_validates_form_schema(client: httpx.AsyncClient) -> None:
    await _login(client)
    form_page = await client.get(f"{ADMIN_PATH}/notes?new=1")
    response = await client.post(f"{ADMIN_PATH}/notes", data={"csrf": _csrf(form_page.text)})
    assert response.status_code == 422
    assert "title" in response.text


async def test_create_requires_csrf(client: httpx.AsyncClient) -> None:
    await _login(client)
    response = await client.post(f"{ADMIN_PATH}/notes", data={"title": "无 CSRF"})
    assert response.status_code == 403


async def test_list_rows_are_clickable_for_detail(client: httpx.AsyncClient) -> None:
    await _login(client)
    listing = await client.get(f"{ADMIN_PATH}/notes")
    assert f"data-href='{ADMIN_PATH}/notes/" in listing.text
    script = await client.get(f"{ADMIN_PATH}/static/admin.js")
    assert "data-href" in script.text


async def test_detail_page_edits_record(client: httpx.AsyncClient) -> None:
    await _login(client)
    listing = await client.get(f"{ADMIN_PATH}/notes")
    detail_href = re.search(rf"href='({ADMIN_PATH}/notes/[0-9a-f-]{{36}})'", listing.text)
    assert detail_href is not None
    detail = await client.get(detail_href.group(1))
    assert detail.status_code == 200
    assert "编辑" in detail.text

    response = await client.post(
        detail_href.group(1),
        data={"csrf": _csrf(detail.text), "title": "已修改标题"},
    )
    assert response.status_code in {302, 303}
    saved = await client.get(response.headers["location"])
    assert "已修改标题" in saved.text
    assert "已保存" in saved.text

    audit = await client.get(f"{ADMIN_PATH}/audit")
    assert "update" in audit.text
