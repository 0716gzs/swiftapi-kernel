"""HTTP 基础设施边界：Headers、traceparent、App 停机与生命周期失败。"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import httpx
import pytest

from swiftapi.core.http import App
from swiftapi.core.http.types import Headers, MutableHeaders
from swiftapi.core.observability import context as ctx


def test_headers_are_case_insensitive() -> None:
    headers = Headers([(b"Content-Type", b"application/json"), (b"X-A", b"1")])
    assert headers.get("content-type") == "application/json"
    assert headers["x-a"] == "1"
    assert "X-A" in headers
    assert dict(headers.items()) == {"content-type": "application/json", "x-a": "1"}
    assert headers.raw[0][0] == b"Content-Type"
    assert len(headers) == 2


def test_mutable_headers_set_append_remove() -> None:
    message: dict[str, Any] = {}
    mutable = MutableHeaders(message)
    mutable["X-A"] = "1"
    mutable.append("X-B", "2")
    mutable["X-A"] = "3"  # 覆盖而非重复
    assert mutable.get("x-a") == "3"
    assert "X-B" in mutable
    assert [v for k, v in message["headers"] if k == b"x-a"] == [b"3"]


def test_traceparent_parsing() -> None:
    trace = "4bf92f3577b34da6a3ce929d0e0e4736"
    parent = f"00-{trace}-00f067aa0ba902b7-01"
    assert ctx.parse_traceparent(parent) == (trace, "00f067aa0ba902b7")
    assert ctx.parse_traceparent("garbage") is None
    assert ctx.parse_traceparent(None) is None
    assert ctx.parse_traceparent("00-" + "0" * 32 + "-" + "0" * 16 + "-01") is None


def test_context_binding_helpers() -> None:
    token = ctx.bind(request_id="rid-123", traceparent=None)
    try:
        assert ctx.request_id() == "rid-123"
        assert ctx.trace_id() and len(ctx.trace_id() or "") == 32
        tenant_token = ctx.with_tenant("acme")
        assert ctx.tenant_id() == "acme"
        if tenant_token:
            ctx._ctx.reset(tenant_token)
        user_token = ctx.with_user("u-1")
        assert ctx.current() is not None
        if user_token:
            ctx._ctx.reset(user_token)
    finally:
        ctx.unbind(token)
    assert ctx.current() is None
    assert ctx.with_tenant("x") is None  # 没有上下文时返回 None


async def test_lifespan_failure_is_reported() -> None:
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def broken(_app: App):
        raise RuntimeError("依赖图不完整")
        yield  # pragma: no cover

    app = App(title="t", version="0", openapi_url="", lifespan=broken)
    sent: list[dict[str, Any]] = []
    messages = [{"type": "lifespan.startup"}, {"type": "lifespan.shutdown"}]

    async def receive():
        return messages.pop(0)

    async def send(message):
        sent.append(message)

    await app._handle_lifespan(receive, send)
    assert sent[0]["type"] == "lifespan.startup.failed"
    assert "依赖图不完整" in sent[0]["message"]


async def test_draining_rejects_new_requests() -> None:
    app = App(title="t", version="0", openapi_url="")

    @app.get("/ping")
    async def ping() -> dict[str, str]:
        return {"ok": "1"}

    app.begin_drain()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as client:
        response = await client.get("/ping")
    assert response.status_code == 503
    assert response.json()["code"] == "SERVICE_DRAINING"


async def test_active_request_blocks_idle() -> None:
    app = App(title="t", version="0", openapi_url="")

    @app.get("/slow")
    async def slow() -> dict[str, str]:
        await asyncio.sleep(0.05)
        return {"ok": "1"}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as client:
        task = asyncio.create_task(client.get("/slow"))
        await asyncio.sleep(0.01)
        assert await app.wait_idle(0.01) is False, "在飞请求未结束，不应判定 idle"
        await task
        assert await app.wait_idle(0.5) is True


class _FakeResult:
    def __init__(self, rowcount: int) -> None:
        self.rowcount = rowcount


class _FakeBind:
    def __init__(self, name: str) -> None:
        self.dialect = type("D", (), {"name": name})()


class _FakeSession:
    def __init__(self, dialect: str, rowcount: int = 1) -> None:
        self.bind = _FakeBind(dialect)
        self.rowcount = rowcount

    async def execute(self, statement: Any) -> _FakeResult:
        return _FakeResult(self.rowcount)


@pytest.mark.parametrize("dialect", ["sqlite", "postgresql", "mysql"])
async def test_mark_processed_per_dialect(dialect: str) -> None:
    from swiftapi.core.messaging.idempotency import mark_processed

    assert await mark_processed(_FakeSession(dialect), uuid.uuid4(), "c1") is True
    assert await mark_processed(_FakeSession(dialect, rowcount=0), uuid.uuid4(), "c1") is False


async def test_mark_processed_unknown_dialect() -> None:
    from swiftapi.core.messaging.idempotency import mark_processed

    with pytest.raises(NotImplementedError):
        await mark_processed(_FakeSession("oracle"), uuid.uuid4(), "c1")
