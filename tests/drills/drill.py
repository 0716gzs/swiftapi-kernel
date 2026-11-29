"""故障注入演练：DB 断连 / Redis 超时 / 下游 100% 失败。

依赖：toxiproxy（127.0.0.1:8474）+ redis（6399）+ 本地桩服务。
    python tests/drills/drill.py
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx

from swiftapi.app.factory import build_app
from swiftapi.config.settings import Settings
from swiftapi.core.cache.redis import RedisCache
from swiftapi.core.resilience.circuit_breaker import CircuitBreaker, CircuitOpenError
from swiftapi.core.resilience.client import OutboundClient
from swiftapi.core.resilience.retry import RetryPolicy

TOXI = "http://127.0.0.1:8474"
RESULTS: list[dict[str, object]] = []


def record(name: str, ok: bool, detail: str) -> None:
    RESULTS.append({"case": name, "ok": ok, "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")


def _stub_500() -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(500)
            self.end_headers()
            self.wfile.write(b"boom")

        def log_message(self, *_args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 8077), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


async def case_db_down() -> None:
    settings = Settings(
        app={"env": "test"},
        database={"url": "postgresql+asyncpg://u:p@127.0.0.1:1/none"},
        docs={"enabled": False},
        observability={"log_level": "ERROR", "log_format": "console"},
    )
    app = build_app(settings)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test", timeout=5
    ) as client:
        live = await client.get("/livez")
        ready = await client.get("/readyz")
    record(
        "DB 断连：livez 仍 200、readyz 503",
        live.status_code == 200 and ready.status_code == 503,
        f"livez={live.status_code} readyz={ready.status_code}",
    )


async def case_redis_timeout() -> None:
    async with httpx.AsyncClient(base_url=TOXI, timeout=5) as toxi:
        await toxi.post(
            "/proxies/redis/toxics",
            json={"name": "t", "type": "timeout", "attributes": {"timeout": 1}},
        )
    cache = RedisCache("redis://127.0.0.1:26379/0", max_connections=2)
    started = time.perf_counter()
    failed = False
    try:
        await asyncio.wait_for(cache.get("k"), timeout=2)
    except Exception:
        failed = True
    elapsed = (time.perf_counter() - started) * 1000
    await cache.close()
    async with httpx.AsyncClient(base_url=TOXI, timeout=5) as toxi:
        await toxi.delete("/proxies/redis/toxics/t")
    record(
        "Redis 超时：缓存调用快速失败（<1500ms），不挂住请求",
        failed and elapsed < 1500,
        f"raised={failed} elapsed={elapsed:.0f}ms",
    )


async def case_downstream_failure() -> None:
    client = OutboundClient(
        base_url="http://127.0.0.1:8077",
        timeout_s=0.5,
        retry=RetryPolicy(max_attempts=1, base_delay_s=0.01),
        breaker=CircuitBreaker(name="stub", min_calls=2, failure_threshold=0.5, recovery_time_s=60),
    )
    for _ in range(2):
        with suppress(Exception):
            await client.request("GET", "/fail")
    started = time.perf_counter()
    fast_failed = False
    try:
        await client.request("GET", "/fail")
    except CircuitOpenError:
        fast_failed = True
    elapsed = (time.perf_counter() - started) * 1000
    await client.aclose()
    record(
        "下游 100% 失败：熔断打开后快速失败（<50ms）",
        fast_failed and elapsed < 50,
        f"circuit_open={fast_failed} elapsed={elapsed:.1f}ms",
    )


async def case_redis_functional() -> None:
    cache = RedisCache("redis://127.0.0.1:6399/0", max_connections=2)
    await cache.set("drill", b"1", 5)
    value = await cache.get("drill")
    await cache.delete("drill")
    await cache.close()
    record("恢复后 Redis 正常读写", value == b"1", f"value={value!r}")


async def main() -> None:
    server = _stub_500()
    try:
        await case_db_down()
        await case_redis_timeout()
        await case_downstream_failure()
        await case_redis_functional()
    finally:
        server.shutdown()
    print(json.dumps({"passed": sum(1 for r in RESULTS if r["ok"]), "total": len(RESULTS)}))


if __name__ == "__main__":
    asyncio.run(main())
