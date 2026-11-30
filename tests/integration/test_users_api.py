"""users 模块端到端：租户隔离 + 权限 + 契约校验。"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from uuid import UUID

import httpx
import pytest
from tests.conftest import database_url

from swiftapi.app.factory import build_app
from swiftapi.config.settings import Settings
from swiftapi.core.db.engine import create_database
from swiftapi.core.security.principal import Principal
from swiftapi.core.tenant.catalog import StaticTenantCatalog
from swiftapi.db import BaseModel


class _PrincipalMiddleware:
    """测试替身：P4 之前用它注入 Principal（认证本体不在本模块）。"""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
            role = headers.get("x-test-role", "admin")
            scope.setdefault("state", {})["principal"] = Principal(
                subject=uuid.uuid4(), roles=frozenset({role})
            )
        await self.app(scope, receive, send)


@pytest.fixture()
def settings(tmp_path) -> Settings:
    return Settings(
        app={"env": "test"},
        database={"url": database_url(tmp_path, "users")},
        tenant={
            "enabled": True,
            "resolver": ["header"],
            "trust_header": True,  # 测试模拟"可信网关已剥离客户端头"
            "default_slug": "acme",
        },
        observability={"log_level": "WARNING", "log_format": "console"},
        docs={"enabled": False},
    )


@pytest.fixture()
async def app(settings: Settings):
    database = create_database(settings)
    async with database.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.drop_all)
        await connection.run_sync(BaseModel.metadata.create_all)
    await database.aclose()

    application = build_app(settings)
    catalog: StaticTenantCatalog = application.state.tenant_catalog
    catalog.register("acme")
    catalog.register("beta")
    application.add_middleware(_PrincipalMiddleware)
    return application


@pytest.fixture()
async def client(app) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as instance:
        yield instance


def _headers(tenant: str = "acme", role: str = "admin") -> dict[str, str]:
    return {"x-tenant-id": tenant, "x-test-role": role}


async def test_create_user_hides_password(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/api/v1/users",
        json={"email": "Alice@Example.com", "display_name": "Alice", "password": "s3cret-pass"},
        headers=_headers(),
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["email"] == "alice@example.com", "email 应被规范化"
    assert "password" not in response.text
    assert "password_hash" not in response.text


async def test_duplicate_email_conflicts(client: httpx.AsyncClient) -> None:
    payload = {"email": "dup@example.com", "display_name": "Dup", "password": "s3cret-pass"}
    assert (await client.post("/api/v1/users", json=payload, headers=_headers())).status_code == 201
    duplicate = await client.post("/api/v1/users", json=payload, headers=_headers())
    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == "USER_EMAIL_TAKEN"


async def test_invalid_email_is_422(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/api/v1/users",
        json={"email": "not-an-email", "display_name": "X", "password": "s3cret-pass"},
        headers=_headers(),
    )
    assert response.status_code == 422
    assert response.json()["errors"][0]["loc"] == ["body", "email"]


async def test_list_and_pagination(client: httpx.AsyncClient) -> None:
    for index in range(3):
        await client.post(
            "/api/v1/users",
            json={"email": f"u{index}@example.com", "display_name": f"U{index}", "password": "s3cret-pass"},
            headers=_headers(),
        )
    response = await client.get("/api/v1/users?limit=2&offset=0", headers=_headers())
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 3
    assert len(body["items"]) == 2


async def test_get_and_patch(client: httpx.AsyncClient) -> None:
    created = (
        await client.post(
            "/api/v1/users",
            json={"email": "p@example.com", "display_name": "Before", "password": "s3cret-pass"},
            headers=_headers(),
        )
    ).json()
    user_id = created["id"]

    fetched = await client.get(f"/api/v1/users/{user_id}", headers=_headers())
    assert fetched.status_code == 200

    patched = await client.patch(
        f"/api/v1/users/{user_id}", json={"display_name": "After"}, headers=_headers()
    )
    assert patched.status_code == 200
    assert patched.json()["display_name"] == "After"


async def test_cross_tenant_get_is_404(client: httpx.AsyncClient) -> None:
    created = (
        await client.post(
            "/api/v1/users",
            json={"email": "t@example.com", "display_name": "T", "password": "s3cret-pass"},
            headers=_headers("acme"),
        )
    ).json()

    other = await client.get(f"/api/v1/users/{created['id']}", headers=_headers("beta"))
    assert other.status_code == 404
    assert other.json()["code"] == "USER_NOT_FOUND"


async def test_missing_tenant_is_400(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/users")
    assert response.status_code == 400
    assert response.json()["code"] == "TENANT_REQUIRED"


async def test_readonly_role_cannot_write(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/api/v1/users",
        json={"email": "ro@example.com", "display_name": "RO", "password": "s3cret-pass"},
        headers=_headers(role="member"),
    )
    assert response.status_code == 403
    assert response.json()["code"] == "PERMISSION_DENIED"


async def test_delete_then_404(client: httpx.AsyncClient) -> None:
    created = (
        await client.post(
            "/api/v1/users",
            json={"email": "d@example.com", "display_name": "D", "password": "s3cret-pass"},
            headers=_headers(),
        )
    ).json()
    deleted = await client.delete(f"/api/v1/users/{created['id']}", headers=_headers())
    assert deleted.status_code == 204
    gone = await client.get(f"/api/v1/users/{UUID(created['id'])}", headers=_headers())
    assert gone.status_code == 404
