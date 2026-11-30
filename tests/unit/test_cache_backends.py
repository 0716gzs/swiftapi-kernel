"""缓存后端与工厂：Redis 用假客户端覆盖，避免依赖外部服务。"""

from __future__ import annotations

import pytest

from swiftapi.config.settings import Settings
from swiftapi.core.cache.decorators import cached
from swiftapi.core.cache.factory import create_cache
from swiftapi.core.cache.memory import MemoryCache
from swiftapi.core.cache.null import NullCache
from swiftapi.core.cache.redis import RedisCache


class _FakePipeline:
    def __init__(self, client: _FakeRedis) -> None:
        self.client = client

    def incr(self, key: str) -> None:
        self.key = key
        self.client.store[key] = self.client.store.get(key, 0) + 1

    def expire(self, key: str, ttl: int, nx: bool = False) -> None:
        return None

    async def execute(self) -> list[object]:
        return [self.client.store.get(self.key, 1), True]


class _FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, int] = {}
        self.closed = False

    async def get(self, key: str) -> bytes | None:
        value = self.store.get(key)
        return None if value is None else str(value).encode()

    async def set(self, key: str, value: bytes, ex: int | None = None) -> None:
        self.store[key] = int(value) if value.isdigit() else 0

    async def delete(self, *keys: str) -> int:
        return sum(1 for key in keys if self.store.pop(key, None) is not None)

    def pipeline(self) -> _FakePipeline:
        return _FakePipeline(self)

    async def aclose(self) -> None:
        self.closed = True


async def test_redis_cache_roundtrip_with_fake_client() -> None:
    fake = _FakeRedis()
    cache = RedisCache("redis://ignored", client=fake)

    await cache.set("counter", b"1", 10)
    assert await cache.get("counter") == b"1"
    assert await cache.incr("counter", 60) == 2
    assert await cache.delete("counter") == 1
    assert await cache.get("counter") is None

    await cache.close()
    assert fake.closed is True


def _settings(**cache) -> Settings:
    base = {"enabled": True, "backend": "memory"}
    base.update(cache)
    return Settings(app={"env": "test"}, cache=base, docs={"enabled": False})


def test_factory_returns_null_when_disabled() -> None:
    assert isinstance(
        create_cache(Settings(app={"env": "test"}, docs={"enabled": False})), NullCache
    )


def test_factory_selects_memory_and_redis() -> None:
    assert isinstance(create_cache(_settings()), MemoryCache)

    redis_cache = create_cache(_settings(backend="redis", url="redis://127.0.0.1:6399/0"))
    assert isinstance(redis_cache, RedisCache)


def test_factory_rejects_mongodb_until_implemented() -> None:
    with pytest.raises(NotImplementedError):
        create_cache(
            _settings(backend="mongodb", url=None)
        ) if False else create_cache(
            Settings(
                app={"env": "test"},
                cache={"enabled": True, "backend": "mongodb"},
                document={"uri": "mongodb://x"},
                docs={"enabled": False},
            )
        )


async def test_cached_propagates_loader_error() -> None:
    cache = MemoryCache()

    async def boom() -> bytes:
        raise RuntimeError("upstream down")

    with pytest.raises(RuntimeError):
        await cached(cache, "key", boom, ttl_s=10)
