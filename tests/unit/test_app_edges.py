"""App 边界行为：停机等待、非 HTTP scope 透传。"""

from __future__ import annotations

import asyncio

import httpx

from swiftapi.core.http import App


async def test_wait_idle_times_out_with_active_request() -> None:
    app = App(title="t", version="0", openapi_url="")
    app._active = 1
    app._idle.clear()

    started = asyncio.get_running_loop().time()
    assert await app.wait_idle(0.05) is False
    assert asyncio.get_running_loop().time() - started >= 0.04

    app._active = 0
    app._idle.set()
    assert await app.wait_idle(0.05) is True


async def test_non_http_scope_passes_through() -> None:
    app = App(title="t", version="0", openapi_url="")
    seen: list[str] = []

    async def _receive():
        return {"type": "websocket.connect"}

    async def _send(message):
        seen.append(message["type"])

    async def _inner(scope, receive, send):
        await send({"type": "websocket.accept"})

    app._stack = _inner
    await app({"type": "websocket", "path": "/ws"}, _receive, _send)
    assert seen == ["websocket.accept"]


async def test_head_request_has_no_body() -> None:
    app = App(title="t", version="0", openapi_url="")

    @app.get("/ping")
    async def ping() -> dict[str, str]:
        return {"ok": "1"}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as client:
        response = await client.head("/ping")

    assert response.status_code == 200
    assert response.content == b""
