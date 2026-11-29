"""CORS 与流式响应（评审 P1-6 的最小闭环）。"""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest

from swiftapi.app.factory import build_app
from swiftapi.config.settings import Settings
from swiftapi.core.errors.handlers import register_exception_handlers
from swiftapi.core.http import App, StreamingResponse


@pytest.fixture()
def cors_app(tmp_path) -> App:
    settings = Settings(
        app={"env": "test"},
        database={"url": f"sqlite+aiosqlite:///{tmp_path}/cors.db"},
        security={"cors_allow_origins": ["https://console.example.com"]},
        observability={"log_level": "WARNING", "log_format": "console"},
        docs={"enabled": False},
    )
    return build_app(settings)


async def test_preflight_allowed_origin(cors_app: App) -> None:
    transport = httpx.ASGITransport(app=cors_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.options(
            "/livez",
            headers={
                "origin": "https://console.example.com",
                "access-control-request-method": "GET",
            },
        )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "https://console.example.com"
    assert "GET" in response.headers["access-control-allow-methods"]


async def test_preflight_disallowed_method(cors_app: App) -> None:
    transport = httpx.ASGITransport(app=cors_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.options(
            "/livez",
            headers={
                "origin": "https://console.example.com",
                "access-control-request-method": "TRACE",
            },
        )
    assert response.status_code == 403


async def test_actual_request_gets_cors_headers(cors_app: App) -> None:
    transport = httpx.ASGITransport(app=cors_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/livez", headers={"origin": "https://console.example.com"})
    assert response.headers["access-control-allow-origin"] == "https://console.example.com"
    assert "origin" in response.headers["vary"].lower()


async def test_foreign_origin_gets_no_cors_headers(cors_app: App) -> None:
    transport = httpx.ASGITransport(app=cors_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/livez", headers={"origin": "https://evil.example"})
    assert "access-control-allow-origin" not in response.headers


async def test_streaming_response_sends_chunks() -> None:
    app = App(title="stream", version="0", openapi_url="")
    register_exception_handlers(app)

    async def gen() -> AsyncIterator[bytes]:
        for index in range(3):
            yield f"chunk-{index};".encode()

    @app.get("/stream")
    async def stream() -> StreamingResponse:
        return StreamingResponse(gen(), media_type="text/plain")

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/stream")
    assert response.status_code == 200
    assert response.text == "chunk-0;chunk-1;chunk-2;"
