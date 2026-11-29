"""中间件行为：ID 透传、安全头、请求体上限（架构文档 §9.2）。"""

from __future__ import annotations

import httpx

from swiftapi.app.factory import build_app
from swiftapi.config.settings import Settings


async def test_request_id_generated(client: httpx.AsyncClient) -> None:
    response = await client.get("/livez")
    assert response.headers["x-request-id"]
    assert len(response.headers["x-request-id"]) == 32
    assert response.headers["x-trace-id"]


async def test_request_id_echoed(client: httpx.AsyncClient) -> None:
    response = await client.get("/livez", headers={"x-request-id": "abc123def456"})
    assert response.headers["x-request-id"] == "abc123def456"


async def test_invalid_request_id_replaced(client: httpx.AsyncClient) -> None:
    response = await client.get("/livez", headers={"x-request-id": "bad id\r\ninjected"})
    assert response.headers["x-request-id"] != "bad id\r\ninjected"
    assert len(response.headers["x-request-id"]) == 32


async def test_traceparent_propagation(client: httpx.AsyncClient) -> None:
    trace_id = "4bf92f3577b34da6a3ce929d0e0e4736"
    header = f"00-{trace_id}-00f067aa0ba902b7-01"
    response = await client.get("/livez", headers={"traceparent": header})
    assert response.headers["x-trace-id"] == trace_id


async def test_invalid_traceparent_ignored(client: httpx.AsyncClient) -> None:
    response = await client.get("/livez", headers={"traceparent": "garbage"})
    assert len(response.headers["x-trace-id"]) == 32


async def test_security_headers_present(client: httpx.AsyncClient) -> None:
    response = await client.get("/livez")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert "default-src 'self'" in response.headers["content-security-policy"]


async def test_body_limit_returns_problem_json(settings: Settings) -> None:
    app = build_app(settings)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/livez",
            content=b"x" * (settings.server.max_request_body_bytes + 1),
            headers={"content-type": "application/json"},
        )
    assert response.status_code == 413
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["code"] == "PAYLOAD_TOO_LARGE"


async def test_metrics_expose_red_metrics(client: httpx.AsyncClient) -> None:
    await client.get("/livez")
    response = await client.get("/metrics")
    assert response.status_code == 200
    body = response.text
    assert "http_server_requests_total" in body
    assert "http_server_request_duration_seconds" in body
