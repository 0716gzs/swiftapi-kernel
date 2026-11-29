"""缓存：TTL、原子自增、单飞防击穿。"""

from __future__ import annotations

import asyncio

from swiftapi.core.cache.decorators import cached
from swiftapi.core.cache.keys import cache_key
from swiftapi.core.cache.memory import MemoryCache
from swiftapi.core.cache.null import NullCache


async def test_memory_set_get_delete() -> None:
    cache = MemoryCache()
    assert await cache.get("k") is None
    await cache.set("k", b"v", 10)
    assert await cache.get("k") == b"v"
    assert await cache.delete("k") == 1
    assert await cache.get("k") is None


async def test_memory_ttl_expires() -> None:
    cache = MemoryCache()
    await cache.set("k", b"v", 1)
    await asyncio.sleep(1.05)
    assert await cache.get("k") is None


async def test_memory_incr_is_atomic() -> None:
    cache = MemoryCache()
    results = await asyncio.gather(*(cache.incr("counter", 60) for _ in range(20)))
    assert sorted(results) == list(range(1, 21))


async def test_null_cache_never_hits() -> None:
    cache = NullCache()
    await cache.set("k", b"v")
    assert await cache.get("k") is None


async def test_singleflight_loads_once() -> None:
    cache = MemoryCache()
    calls = {"n": 0}

    async def loader() -> bytes:
        calls["n"] += 1
        await asyncio.sleep(0.02)
        return b"payload"

    results = await asyncio.gather(
        *(cached(cache, "hot", loader, ttl_s=60) for _ in range(10))
    )
    assert set(results) == {b"payload"}
    assert calls["n"] == 1, "同一 key 并发未命中只允许一次回源"


def test_cache_key_includes_tenant() -> None:
    from uuid import uuid4

    from swiftapi.core.tenant.context import TenantContext, bind_tenant, reset_tenant

    key = cache_key("users", "user", "42")
    assert "users:user:42" in key

    token = bind_tenant(TenantContext(id=uuid4(), slug="acme"))
    try:
        scoped = cache_key("users", "user", "42")
    finally:
        reset_tenant(token)
    assert scoped != key
    assert scoped.startswith("t:")
