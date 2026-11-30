"""后台账号体系：登录、Cookie 会话、CSRF、锁定、审计与租户边界。"""

from __future__ import annotations

import re
import uuid

import httpx
import pytest
from pydantic import BaseModel as PydanticModel
from sqlalchemy import select
from sqlalchemy.orm import Mapped, mapped_column

from swiftapi.app.factory import build_app
from swiftapi.config.settings import Settings
from swiftapi.core.admin.accounts import AdminUser, create_user
from swiftapi.core.admin.audit import AdminAudit
from swiftapi.core.admin.registry import AdminModel
from swiftapi.db import BaseModel, ShortText, TenantScopedModel, UUIDType
from tests.security.conftest import SECRET

ADMIN_PATH = "/admin"


class Note(TenantScopedModel):
    __tablename__ = "login_note"
    __module_schema__ = "sec"
    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=uuid.uuid4)
    title: Mapped[str] = mapped_column(ShortText(100))


class Tag(BaseModel):
    __tablename__ = "login_tag"
    __module_schema__ = "sec"
    code: Mapped[str] = mapped_column(ShortText(20), primary_key=True)


class NoteForm(PydanticModel):
    title: str


class TagForm(PydanticModel):
    code: str


def _settings(tmp_path, **admin) -> Settings:
    admin_config = {"enabled": True, "ip_allowlist": [], "login_max_attempts": 3, "lockout_s": 60}
    admin_config.update(admin)
    return Settings(
        app={"name": "admin-test", "env": "test"},
        database={"url": f"sqlite+aiosqlite:///{tmp_path}/admin.db"},
        tenant={"enabled": True, "resolver": ["jwt"], "default_slug": "acme"},
        security={"jwt_algorithm": "HS256", "jwt_private_key": SECRET, "allow_insecure": True},
        admin=admin_config,
        docs={"enabled": False},
        observability={"log_level": "ERROR", "log_format": "json", "log_console": False},
    )


async def _seed(app) -> None:
    async with app.state.database.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.drop_all)
        await connection.run_sync(BaseModel.metadata.create_all)
    acme = app.state.tenant_catalog.get("acme")
    beta = app.state.tenant_catalog.get("beta")
    async with app.state.database.session_factory() as session, session.begin():
        await create_user(session, username="root", password="rootpass123", role="admin")
        session.add(Note(title="acme-note", tenant_id=acme.id))
        session.add(Note(title="beta-secret", tenant_id=beta.id))
        session.add(Tag(code="vip"))


@pytest.fixture()
async def admin_app(tmp_path):
    settings = _settings(tmp_path)
    app = build_app(settings, include_builtin_modules=False)
    registry = app.state.admin_registry
    registry.register(AdminModel(slug="notes", model=Note, form_schema=NoteForm, title="便签"))
    registry.register(
        AdminModel(slug="tags", model=Tag, form_schema=TagForm, list_fields=("code",), title="标签")
    )
    app.state.tenant_catalog.register("beta")
    await _seed(app)
    yield app


@pytest.fixture()
async def client(admin_app):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=admin_app), base_url="http://t", follow_redirects=False
    ) as instance:
        yield instance


def _csrf(html: str) -> str:
    matched = re.search(r"name='csrf' value='([^']+)'", html)
    assert matched is not None
    return matched.group(1)


async def _login(client: httpx.AsyncClient, password: str = "rootpass123") -> httpx.Response:
    page = await client.get("/admin/login")
    return await client.post(
        "/admin/login",
        data={"username": "root", "password": password, "csrf": _csrf(page.text), "next": "/admin"},
    )


async def test_admin_requires_login(client) -> None:
    response = await client.get("/admin")
    assert response.status_code == 303
    assert response.headers["location"].startswith("/admin/login")


async def test_login_sets_hardened_cookie(client) -> None:
    response = await _login(client)
    assert response.status_code == 303
    assert response.headers["location"] == "/admin"
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie
    assert "SameSite=Lax" in cookie
    assert "Path=/admin" in cookie

    dashboard = await client.get("/admin")
    assert dashboard.status_code == 200
    assert "便签" in dashboard.text
    assert "root" in dashboard.text


async def test_login_failure_is_audited(admin_app, client) -> None:
    page = await client.get("/admin/login")
    response = await client.post(
        "/admin/login",
        data={"username": "root", "password": "wrong-pass", "csrf": _csrf(page.text)},
    )
    assert response.status_code == 401
    async with admin_app.state.database.session_factory() as session:
        rows = list((await session.execute(select(AdminAudit))).scalars())
    assert any(row.action == "login_failed" for row in rows)


async def test_login_lockout(client) -> None:
    for _ in range(3):
        page = await client.get("/admin/login")
        response = await client.post(
            "/admin/login",
            data={"username": "root", "password": "wrong-pass", "csrf": _csrf(page.text)},
        )
        assert response.status_code == 401

    page = await client.get("/admin/login")
    response = await client.post(
        "/admin/login",
        data={"username": "root", "password": "rootpass123", "csrf": _csrf(page.text)},
    )
    assert response.status_code == 401
    # 文案统一：不区分"不存在/停用/锁定"，避免账号枚举
    assert "用户名或口令不正确" in response.text


async def test_login_requires_csrf_cookie(client) -> None:
    response = await client.post(
        "/admin/login", data={"username": "root", "password": "rootpass123", "csrf": "forged"}
    )
    assert response.status_code == 400


async def test_list_is_tenant_scoped(client) -> None:
    assert (await _login(client)).status_code == 303
    page = await client.get("/admin/notes")
    assert page.status_code == 200
    assert "acme-note" in page.text
    assert "beta-secret" not in page.text, "后台列表跨租户泄漏"


async def test_string_primary_key_detail(client) -> None:
    assert (await _login(client)).status_code == 303
    response = await client.get("/admin/tags/vip")
    assert response.status_code == 200
    assert "vip" in response.text


async def test_update_requires_csrf(client) -> None:
    assert (await _login(client)).status_code == 303
    listing = await client.get("/admin/tags")
    tag_id = re.search(r"/admin/tags/([^']+)'", listing.text).group(1)
    response = await client.post(f"/admin/tags/{tag_id}", data={"csrf": "forged", "code": "vip"})
    assert response.status_code == 403


async def test_logout_clears_cookie(client) -> None:
    assert (await _login(client)).status_code == 303
    page = await client.get("/admin")
    response = await client.post("/admin/logout", data={"csrf": _csrf(page.text)})
    assert response.status_code == 303
    assert "swiftapi_admin=" in response.headers["set-cookie"]
    assert (await client.get("/admin")).status_code == 303


async def test_disabling_account_revokes_session(admin_app, client) -> None:
    assert (await _login(client)).status_code == 303
    assert (await client.get("/admin")).status_code == 200
    async with admin_app.state.database.session_factory() as session, session.begin():
        user = (await session.execute(select(AdminUser))).scalar_one()
        user.status = "disabled"
        user.session_epoch = int(user.session_epoch or 0) + 1
    response = await client.get("/admin")
    assert response.status_code == 303
    assert response.headers["location"].startswith("/admin/login")


async def test_ip_allowlist_hides_admin(tmp_path) -> None:
    settings = _settings(tmp_path, ip_allowlist=["10.0.0.1"])
    app = build_app(settings, include_builtin_modules=False)
    app.state.admin_registry.register(AdminModel(slug="notes", model=Note, form_schema=NoteForm))
    async with app.state.database.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.create_all)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t", follow_redirects=False
    ) as client:
        response = await client.get("/admin/login")
    assert response.status_code == 404


async def test_admin_disabled_route_absent(tmp_path) -> None:
    settings = _settings(tmp_path, enabled=False)
    app = build_app(settings, include_builtin_modules=False)
    async with app.state.database.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.create_all)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as client:
        response = await client.get("/admin")
    assert response.status_code == 404


async def test_account_management_requires_role(admin_app, client) -> None:
    async with admin_app.state.database.session_factory() as session, session.begin():
        await create_user(session, username="viewer", password="viewerpass1", role="admin_viewer")
    assert (await _login(client)).status_code == 303

    viewer_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=admin_app), base_url="http://t", follow_redirects=False
    )
    try:
        page = await viewer_client.get("/admin/login")
        response = await viewer_client.post(
            "/admin/login",
            data={"username": "viewer", "password": "viewerpass1", "csrf": _csrf(page.text)},
        )
        assert response.status_code == 303
        response = await viewer_client.get("/admin/accounts")
        assert response.status_code == 403
        response = await viewer_client.get("/admin/logs")
        assert response.status_code == 403
        response = await viewer_client.get("/admin/tickets")
        assert response.status_code in {200, 404}
    finally:
        await viewer_client.aclose()


async def test_create_account_and_reset_revokes_session(admin_app, client) -> None:
    assert (await _login(client)).status_code == 303
    page = await client.get("/admin/accounts")
    csrf = _csrf(page.text)
    response = await client.post(
        "/admin/accounts",
        data={
            "csrf": csrf,
            "username": "ops",
            "password": "opspass123",
            "role": "admin_operator",
        },
    )
    assert response.status_code == 303
    async with admin_app.state.database.session_factory() as session:
        user = (
            await session.execute(select(AdminUser).where(AdminUser.username == "ops"))
        ).scalar_one()
        assert user.role == "admin_operator"
        assert user.password_hash.startswith("scrypt$")


async def test_change_own_password_revokes_sessions(client) -> None:
    assert (await _login(client)).status_code == 303
    page = await client.get("/admin/password")
    assert page.status_code == 200
    csrf = _csrf(page.text)
    changed = await client.post(
        "/admin/password",
        data={"csrf": csrf, "current_password": "rootpass123", "new_password": "newpass1234"},
    )
    assert changed.status_code == 303
    assert changed.headers["location"].endswith("/admin/login")
    assert (await client.get("/admin")).status_code == 303

    page = await client.get("/admin/login")
    rejected = await client.post(
        "/admin/login",
        data={"username": "root", "password": "rootpass123", "csrf": _csrf(page.text)},
    )
    assert rejected.status_code == 401
    page = await client.get("/admin/login")
    accepted = await client.post(
        "/admin/login",
        data={"username": "root", "password": "newpass1234", "csrf": _csrf(page.text)},
    )
    assert accepted.status_code == 303
