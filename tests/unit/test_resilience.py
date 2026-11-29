"""韧性组件：重试 / 熔断 / 舱壁（架构文档 §10.8）。"""

from __future__ import annotations

import asyncio

import pytest

from swiftapi.core.resilience.bulkhead import Bulkhead, BulkheadFull
from swiftapi.core.resilience.circuit_breaker import (
    CircuitBreaker,
    CircuitOpenError,
    CircuitState,
)
from swiftapi.core.resilience.retry import RetryExhausted, RetryPolicy, retry_async


async def test_retry_succeeds_after_transient_failures() -> None:
    calls = {"n": 0}

    async def flaky() -> str:
        calls["n"] += 1
        if calls["n"] < 3:
            raise ConnectionError("boom")
        return "ok"

    result = await retry_async(flaky, policy=RetryPolicy(max_attempts=3, base_delay_s=0.001))
    assert result == "ok"
    assert calls["n"] == 3


async def test_retry_exhausted() -> None:
    async def always_fail() -> str:
        raise TimeoutError("slow")

    with pytest.raises(RetryExhausted) as exc:
        await retry_async(always_fail, policy=RetryPolicy(max_attempts=2, base_delay_s=0.001))
    assert exc.value.attempts == 2


async def test_non_idempotent_is_not_retried() -> None:
    calls = {"n": 0}

    async def charge() -> None:
        calls["n"] += 1
        raise ConnectionError("cut")

    with pytest.raises(ConnectionError):
        await retry_async(charge, idempotent=False)
    assert calls["n"] == 1, "非幂等操作重试会造成重复扣款"


async def test_circuit_opens_after_threshold() -> None:
    clock = {"now": 0.0}
    breaker = CircuitBreaker(
        min_calls=2, failure_threshold=0.5, window=4, recovery_time_s=10, clock=lambda: clock["now"]
    )

    async def fail() -> None:
        raise RuntimeError("down")

    for _ in range(2):
        with pytest.raises(RuntimeError):
            await breaker.call(fail)

    assert breaker.state is CircuitState.OPEN
    with pytest.raises(CircuitOpenError):
        await breaker.call(fail)

    clock["now"] = 11
    assert breaker.state is CircuitState.HALF_OPEN


async def test_circuit_closes_after_probe_success() -> None:
    clock = {"now": 0.0}
    breaker = CircuitBreaker(
        min_calls=1, failure_threshold=0.5, recovery_time_s=1, half_open_max=2, clock=lambda: clock["now"]
    )

    async def fail() -> None:
        raise RuntimeError("down")

    async def ok() -> str:
        return "ok"

    with pytest.raises(RuntimeError):
        await breaker.call(fail)
    clock["now"] = 2
    assert breaker.state is CircuitState.HALF_OPEN
    assert await breaker.call(ok) == "ok"
    assert await breaker.call(ok) == "ok"
    assert breaker.state is CircuitState.CLOSED


async def test_bulkhead_rejects_when_queue_full() -> None:
    bulkhead = Bulkhead(limit=1, max_waiting=0)

    async def hold() -> None:
        async with bulkhead:
            await asyncio.sleep(0.05)

    running = asyncio.create_task(hold())
    await asyncio.sleep(0.01)
    with pytest.raises(BulkheadFull):
        async with bulkhead:
            pass
    await running
