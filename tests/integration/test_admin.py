"""管理后台：列表/编辑/审计 + 权限 + CSRF。"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import jwt as pyjwt
import pytest
from sqlalchemy import select
from tests.conftest import database_url

from swiftapi.app.factory import build_app
from swiftapi.config.settings import Settings
from swiftapi.core.admin.audit import AdminAudit
from swiftapi.core.db.engine import create_database
from swiftapi.db import BaseModel
from swiftapi.modules.users.model.user import User

SECRET = "admin-test-secret-key-32-bytes-long"


@pytest.fixture()
def settings(tmp_path) -> Settings:
    return Settings(
        app={"env": "test"},
        database={"url": database_url(tmp_path, "admin")},
        security={"jwt_algorithm": "HS256", "jwt_private_key": SECRET, "allow_insecure": True},
        admin={"enabled": True, "ip_allowlist": []},
        docs={"enabled": False},
        observability={"log_level": "WARNING", "log_format": "console"},
    )


@pytest.fixture()
async def app(settings: Settings):
    database = create_database(settings)
    async with database.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.drop_all)
        await connection.run_sync(BaseModel.metadata.create_all)
        await connection.execute(
            User.__table__.insert().values(
                id=uuid.uuid4(),
                tenant_id=uuid.UUID("00000000-0000-0000-0000-000000000000"),
                email="admin-target@example.com",
                display_name="Before",
                status="active",
                password_hash="x",
                version=1,
                created_at=datetime.now(UTC),
                updated_at=datetime.now(UTC),
            )
        )
    await database.aclose()
    return build_app(settings)


@pytest.fixture()
async def client(app) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as instance:
        yield instance


def _token(roles: list[str], subject: str) -> str:
    payload = {
        "sub": subject,
        "roles": roles,
        "iss": "swiftapi",
        "aud": "swiftapi",
        "exp": datetime.now(UTC) + timedelta(minutes=5),
    }
    return pyjwt.encode(payload, SECRET, algorithm="HS256")


async def test_list_and_edit_with_audit(client: httpx.AsyncClient, settings: Settings) -> None:
    subject = str(uuid.uuid4())
    headers = {"authorization": f"Bearer {_token(['admin'], subject)}"}

    listing = await client.get("/admin/users", headers=headers)
    assert listing.status_code == 200
    assert "admin-target@example.com" in listing.text

    page = await client.get("/admin/users", headers=headers)
    detail = await client.get(
        f"/admin/users/{re.search(r'/admin/users/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})', page.text).group(1)}",  # type: ignore[union-attr]
        headers=headers,
    )
    assert detail.status_code == 200
    csrf = re.search(r"name='csrf' value='([0-9a-f]+)'", detail.text)
    assert csrf is not None

    target = re.search(r'/admin/users/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})', page.text).group(1)  # type: ignore[union-attr]
    updated = await client.post(
        f"/admin/users/{target}",
        data={"csrf": csrf.group(1), "display_name": "After"},
        headers=headers,
    )
    # PRG：写操作 303 回详情页，刷新不会重复提交
    assert updated.status_code == 303
    assert updated.headers["location"].endswith("?saved=1")
    detail_after = await client.get(updated.headers["location"], headers=headers)
    assert "已保存" in detail_after.text

    database = create_database(settings)
    try:
        async with database.session_factory() as session:
            user = (
                await session.execute(select(User).where(User.email == "admin-target@example.com"))
            ).scalar_one()
            audits = list((await session.execute(select(AdminAudit))).scalars())
    finally:
        await database.aclose()

    assert user.display_name == "After"
    assert len(audits) == 1
    assert audits[0].changes["display_name"] == {"before": "Before", "after": "After"}


async def test_csrf_required(client: httpx.AsyncClient) -> None:
    headers = {"authorization": f"Bearer {_token(['admin'], str(uuid.uuid4()))}"}
    page = await client.get("/admin/users", headers=headers)
    target = re.search(r'/admin/users/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})', page.text).group(1)  # type: ignore[union-attr]
    response = await client.post(
        f"/admin/users/{target}", data={"display_name": "Hacked"}, headers=headers
    )
    assert response.status_code == 403
    assert response.json()["code"] == "PERMISSION_DENIED"


async def test_member_cannot_open_admin(client: httpx.AsyncClient) -> None:
    headers = {"authorization": f"Bearer {_token(['member'], str(uuid.uuid4()))}"}
    response = await client.get("/admin/users", headers=headers)
    assert response.status_code == 403


async def test_export_csv(client: httpx.AsyncClient) -> None:
    headers = {"authorization": f"Bearer {_token(['admin'], str(uuid.uuid4()))}"}
    response = await client.get("/admin/users/export.csv", headers=headers)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "admin-target@example.com" in response.text
    assert response.headers["content-disposition"].startswith("attachment")


async def test_admin_js_is_served(client: httpx.AsyncClient) -> None:
    # 交互增强脚本走同源静态路由：默认 CSP 是 script-src 'self'，不能内联
    response = await client.get("/admin/static/admin.js")
    assert response.status_code == 200
    assert "application/javascript" in response.headers["content-type"]
    assert "pointermove" in response.text


async def test_bulk_disable_with_csrf(client: httpx.AsyncClient) -> None:
    subject = str(uuid.uuid4())
    headers = {"authorization": f"Bearer {_token(['admin'], subject)}"}
    page = await client.get("/admin/users", headers=headers)
    csrf = re.search(r"name='csrf' value='([0-9a-f]+)'", page.text)
    target = re.search(r"name='ids' value='([0-9a-f-]+)'", page.text)
    assert csrf and target

    response = await client.post(
        "/admin/users/bulk",
        data={"csrf": csrf.group(1), "ids": target.group(1), "action": "disable"},
        headers=headers,
    )
    assert response.status_code == 303
    listing_after = await client.get("/admin/users", headers=headers)
    assert "disabled" in listing_after.text


async def test_admin_index_and_static(client: httpx.AsyncClient) -> None:
    headers = {"authorization": f"Bearer {_token(['admin'], str(uuid.uuid4()))}"}
    index = await client.get("/admin", headers=headers)
    assert index.status_code == 200
    assert "/admin/users" in index.text
    assert "概览" in index.text


async def test_export_unknown_model_is_404(client: httpx.AsyncClient) -> None:
    headers = {"authorization": f"Bearer {_token(['admin'], str(uuid.uuid4()))}"}
    response = await client.get("/admin/nope/export.csv", headers=headers)
    assert response.status_code == 404


async def test_bulk_rejects_over_limit(client: httpx.AsyncClient) -> None:
    subject = str(uuid.uuid4())
    headers = {"authorization": f"Bearer {_token(['admin'], subject)}"}
    page = await client.get("/admin/users", headers=headers)
    csrf = re.search(r"name='csrf' value='([0-9a-f]+)'", page.text)
    assert csrf

    from urllib.parse import urlencode

    body = urlencode(
        [
            ("csrf", csrf.group(1)),
            *[("ids", str(uuid.uuid4())) for _ in range(101)],
        ]
    )
    response = await client.post(
        "/admin/users/bulk",
        content=body,
        headers={**headers, "content-type": "application/x-www-form-urlencoded"},
    )
    assert response.status_code == 403


async def test_update_without_csrf_is_403(client: httpx.AsyncClient) -> None:
    headers = {"authorization": f"Bearer {_token(['admin'], str(uuid.uuid4()))}"}
    page = await client.get("/admin/users", headers=headers)
    target = re.search(r"name='ids' value='([0-9a-f-]+)'", page.text)
    assert target
    response = await client.post(
        f"/admin/users/{target.group(1)}", data={"display_name": "Hacked"}, headers=headers
    )
    assert response.status_code == 403
