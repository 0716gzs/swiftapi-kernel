"""探针语义：livez 不查依赖，readyz 查依赖且可缓存（架构文档 §26）。"""

from __future__ import annotations

import asyncio

import httpx

from swiftapi.core.db.health import HealthRegistry


async def test_livez_ignores_dependencies(client: httpx.AsyncClient, app) -> None:
    async def broken() -> None:
        raise RuntimeError("db down")

    app.state.health.register("broken", broken)
    app.state.health.invalidate()

    live = await client.get("/livez")
    assert live.status_code == 200
    assert live.json() == {"status": "ok"}

    ready = await client.get("/readyz")
    assert ready.status_code == 503
    payload = ready.json()
    assert payload["status"] == "degraded"
    assert any(check["name"] == "broken" for check in payload["checks"])


async def test_readyz_reports_checks(client: httpx.AsyncClient) -> None:
    response = await client.get("/readyz")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert {item["name"] for item in payload["checks"]} >= {"container"}
    assert all(item["healthy"] for item in payload["checks"])


async def test_health_registry_timeout_is_unhealthy() -> None:
    registry = HealthRegistry(timeout_s=0.01, cache_ttl_s=0)

    async def slow() -> None:
        await asyncio.sleep(0.2)

    registry.register("slow", slow)
    results = await registry.run(use_cache=False)
    assert results[0].healthy is False
    assert results[0].detail and "timeout" in results[0].detail


async def test_health_registry_caches_results() -> None:
    calls: list[int] = []

    async def ok() -> None:
        calls.append(1)

    registry = HealthRegistry(timeout_s=1, cache_ttl_s=60)
    registry.register("ok", ok)
    await registry.run()
    await registry.run()
    assert len(calls) == 1
    await registry.run(use_cache=False)
    assert len(calls) == 2
