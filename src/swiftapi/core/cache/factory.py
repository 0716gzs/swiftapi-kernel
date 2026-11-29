"""按配置选缓存后端：工厂是唯一的"选实现"入口。"""

from __future__ import annotations

from swiftapi.config.settings import CacheBackend as CacheBackendSetting
from swiftapi.config.settings import Settings
from swiftapi.core.cache.base import CacheBackend
from swiftapi.core.cache.memory import MemoryCache
from swiftapi.core.cache.null import NullCache


def create_cache(settings: Settings) -> CacheBackend:
    if not settings.cache.enabled:
        return NullCache()
    if settings.cache.backend is CacheBackendSetting.MEMORY:
        return MemoryCache()
    if settings.cache.backend is CacheBackendSetting.REDIS:
        from swiftapi.core.cache.redis import RedisCache

        assert settings.cache.url is not None  # 启动校验已保证
        return RedisCache(
            settings.cache.url.get_secret_value(),
            max_connections=settings.cache.max_connections,
        )
    if settings.cache.backend is CacheBackendSetting.MONGODB:
        raise NotImplementedError("Mongo 缓存后端在 P4.1 提供（TTL 精度为 eventual）")
    return NullCache()


__all__ = ["create_cache"]
