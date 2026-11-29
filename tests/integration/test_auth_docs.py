"""JWT 认证 + 文档页（P4/P5）。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import httpx
import jwt as pyjwt
import pytest
from tests.conftest import database_url

from swiftapi.app.factory import build_app
from swiftapi.config.settings import Settings
from swiftapi.core.db.engine import create_database
from swiftapi.core.tenant.catalog import StaticTenantCatalog
from swiftapi.db import BaseModel

SECRET = "test-secret-key-with-enough-length-32"


@pytest.fixture()
def settings(tmp_path) -> Settings:
    return Settings(
        app={"env": "test"},
        database={"url": database_url(tmp_path, "auth")},
        tenant={"enabled": True, "resolver": ["jwt", "header"], "default_slug": "acme"},
        security={
            "jwt_algorithm": "HS256",
            "jwt_private_key": SECRET,
            "allow_insecure": True,
        },
        observability={"log_level": "WARNING", "log_format": "console"},
        docs={"enabled": True},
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
    return application


@pytest.fixture()
async def client(app) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as instance:
        yield instance


def _token(*, roles: list[str] | None = None, expired: bool = False) -> str:
    now = datetime.now(UTC)
    payload = {
        "sub": str(uuid.uuid4()),
        "roles": roles or ["admin"],
        "tid": "acme",
        "iss": "swiftapi",
        "aud": "swiftapi",
        "exp": now + (timedelta(seconds=-60) if expired else timedelta(minutes=5)),
    }
    return pyjwt.encode(payload, SECRET, algorithm="HS256")


async def test_valid_token_authorizes(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/api/v1/users",
        json={"email": "jwt@example.com", "display_name": "JWT", "password": "s3cret-pass"},
        headers={"authorization": f"Bearer {_token()}"},
    )
    assert response.status_code == 201, response.text


async def test_tenant_comes_from_claim(client: httpx.AsyncClient) -> None:
    """只带 JWT（无 X-Tenant-Id）也能定位租户。"""
    response = await client.get(
        "/api/v1/users", headers={"authorization": f"Bearer {_token()}"}
    )
    assert response.status_code == 200
    assert response.json()["total"] == 0


async def test_expired_token_is_401(client: httpx.AsyncClient) -> None:
    response = await client.get(
        "/api/v1/users", headers={"authorization": f"Bearer {_token(expired=True)}"}
    )
    assert response.status_code == 401
    assert response.json()["code"] == "TOKEN_EXPIRED"


async def test_missing_token_is_401(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/users")
    assert response.status_code == 401
    assert response.json()["code"] == "UNAUTHENTICATED"


async def test_member_role_cannot_write(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/api/v1/users",
        json={"email": "m@example.com", "display_name": "M", "password": "s3cret-pass"},
        headers={"authorization": f"Bearer {_token(roles=['member'])}"},
    )
    assert response.status_code == 403
    assert response.json()["code"] == "PERMISSION_DENIED"


async def test_docs_page_renders_spec(client: httpx.AsyncClient) -> None:
    response = await client.get("/docs")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    body = response.text
    assert "create_user" in body
    assert "<h2>users</h2>" in body
    assert "/openapi.json" in body


async def test_docs_disabled_is_404(tmp_path) -> None:
    settings = Settings(
        app={"env": "test"},
        database={"url": f"sqlite+aiosqlite:///{tmp_path}/nodocs.db"},
        docs={"enabled": False},
        observability={"log_level": "WARNING", "log_format": "console"},
    )
    app = build_app(settings)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/docs")
    assert response.status_code == 404
