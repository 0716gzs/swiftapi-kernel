"""错误契约：所有错误都是 RFC 9457 problem+json（架构文档 §11.3）。"""

from __future__ import annotations

import httpx
import pytest
from pydantic import BaseModel, Field

from swiftapi.core.errors.base import NotFound, RateLimited


class UserCreate(BaseModel):
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    age: int = Field(ge=18)


@pytest.fixture()
def app_with_routes(app):
    @app.get("/boom")
    async def boom() -> dict[str, str]:
        raise NotFound("user 42 not found")

    @app.get("/throttled")
    async def throttled() -> dict[str, str]:
        raise RateLimited("slow down", retry_after=7)

    @app.post("/users")
    async def create_user(payload: UserCreate) -> dict[str, str]:
        return {"email": payload.email}

    @app.get("/crash")
    async def crash() -> dict[str, str]:
        raise RuntimeError("postgres://user:secret@internal/db")

    return app


async def test_app_error_becomes_problem_json(app_with_routes) -> None:
    transport = httpx.ASGITransport(app=app_with_routes)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/boom")
    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"
    body = response.json()
    assert body["code"] == "NOT_FOUND"
    assert body["type"] == "https://errors.swiftapi.dev/not-found"
    assert body["instance"] == "/boom"
    assert body["trace_id"]


async def test_app_error_keeps_headers(app_with_routes) -> None:
    transport = httpx.ASGITransport(app=app_with_routes)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/throttled")
    assert response.status_code == 429
    assert response.headers["retry-after"] == "7"
    assert response.json()["code"] == "RATE_LIMITED"


async def test_validation_error_has_field_paths_without_echo(app_with_routes) -> None:
    transport = httpx.ASGITransport(app=app_with_routes)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post("/users", json={"email": "not-an-email", "age": 12})
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "VALIDATION_ERROR"
    paths = {tuple(item["loc"]) for item in body["errors"]}
    assert ("body", "email") in paths
    assert ("body", "age") in paths
    # 关键：不回显用户输入值
    assert "not-an-email" not in response.text


async def test_unhandled_error_is_masked(app_with_routes) -> None:
    transport = httpx.ASGITransport(app=app_with_routes, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/crash")
    assert response.status_code == 500
    body = response.json()
    assert body["code"] == "INTERNAL_ERROR"
    assert body["detail"] == "An unexpected error occurred"
    assert "postgres://" not in response.text
    assert "secret" not in response.text


async def test_unknown_route_is_problem_json(client: httpx.AsyncClient) -> None:
    response = await client.get("/does-not-exist")
    assert response.status_code == 404
    assert response.json()["code"] == "NOT_FOUND"


async def test_method_not_allowed_is_problem_json(client: httpx.AsyncClient) -> None:
    response = await client.post("/livez")
    assert response.status_code == 405
    assert response.json()["code"] == "METHOD_NOT_ALLOWED"
