"""空缓存：缓存关闭时的实现（调用方无需写 if cache.enabled）。"""

from __future__ import annotations

from swiftapi.core.cache.base import TTLPrecision


class NullCache:
    name = "disabled"
    ttl_precision = TTLPrecision.EXACT

    async def get(self, key: str) -> bytes | None:
        return None

    async def set(self, key: str, value: bytes, ttl_s: int | None = None) -> None:
        return None

    async def delete(self, *keys: str) -> int:
        return 0

    async def incr(self, key: str, ttl_s: int) -> int:
        return 1

    async def close(self) -> None:
        return None


__all__ = ["NullCache"]
