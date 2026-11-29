"""出站客户端：重试 / 熔断 / 舱壁的组合顺序。"""

from __future__ import annotations

import asyncio

import httpx
import pytest

from swiftapi.core.resilience.bulkhead import Bulkhead, BulkheadFull
from swiftapi.core.resilience.circuit_breaker import CircuitBreaker, CircuitOpenError
from swiftapi.core.resilience.client import OutboundClient, TransientHttpError
from swiftapi.core.resilience.retry import RetryExhausted


def _client(handler, **kwargs) -> OutboundClient:
    return OutboundClient(
        base_url="http://upstream.test",
        transport=httpx.MockTransport(handler),
        **kwargs,
    )


async def test_retries_5xx_for_idempotent() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(503 if calls["n"] < 3 else 200, json={"ok": True})

    client = _client(handler)
    response = await client.request("GET", "/items")
    assert response.status_code == 200
    assert calls["n"] == 3
    await client.aclose()


async def test_non_idempotent_not_retried() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(503)

    client = _client(handler)
    with pytest.raises(TransientHttpError):
        await client.request("POST", "/orders", json={})
    assert calls["n"] == 1, "非幂等写请求重试会重复下单"
    await client.aclose()


async def test_4xx_is_not_retried() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(404)

    client = _client(handler)
    response = await client.request("GET", "/missing")
    assert response.status_code == 404
    assert calls["n"] == 1
    await client.aclose()


async def test_circuit_opens_after_failures() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(500)

    client = _client(
        handler,
        breaker=CircuitBreaker(min_calls=2, failure_threshold=0.5, recovery_time_s=60),
        retry=RetryPolicyShim(),
    )
    for _ in range(2):
        with pytest.raises((TransientHttpError, RetryExhausted)):
            await client.request("GET", "/x")

    with pytest.raises(CircuitOpenError):
        await client.request("GET", "/x")
    await client.aclose()


async def test_bulkhead_limits_concurrency() -> None:
    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.05)
        return httpx.Response(200)

    client = OutboundClient(
        base_url="http://upstream.test",
        transport=httpx.MockTransport(slow),
        bulkhead=Bulkhead(limit=1, max_waiting=0),
    )
    first = asyncio.create_task(client.request("GET", "/slow"))
    await asyncio.sleep(0.01)
    with pytest.raises(BulkheadFull):
        await client.request("GET", "/slow")
    await first
    await client.aclose()


def RetryPolicyShim():  # noqa: N802 - 测试内构造单次重试策略
    from swiftapi.core.resilience.retry import RetryPolicy

    return RetryPolicy(max_attempts=1, base_delay_s=0.001)
