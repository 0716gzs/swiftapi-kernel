"""进程内缓存：本地开发与单测默认后端（生产禁用，多副本不一致）。"""

from __future__ import annotations

import asyncio
import time

from swiftapi.core.cache.base import TTLPrecision


class MemoryCache:
    name = "memory"
    ttl_precision = TTLPrecision.EXACT

    def __init__(self) -> None:
        self._data: dict[str, tuple[float | None, bytes]] = {}
        self._lock = asyncio.Lock()

    def _expired(self, key: str) -> bool:
        entry = self._data.get(key)
        if entry is None:
            return True
        expires_at, _ = entry
        if expires_at is None:
            return False
        if expires_at <= time.monotonic():
            self._data.pop(key, None)
            return True
        return False

    async def get(self, key: str) -> bytes | None:
        async with self._lock:
            if self._expired(key):
                return None
            return self._data[key][1]

    async def set(self, key: str, value: bytes, ttl_s: int | None = None) -> None:
        async with self._lock:
            expires_at = time.monotonic() + ttl_s if ttl_s else None
            self._data[key] = (expires_at, value)

    async def delete(self, *keys: str) -> int:
        async with self._lock:
            return sum(1 for key in keys if self._data.pop(key, None) is not None)

    async def incr(self, key: str, ttl_s: int) -> int:
        async with self._lock:
            current = 0 if self._expired(key) else int(self._data[key][1])
            value = current + 1
            self._data[key] = (time.monotonic() + ttl_s, str(value).encode())
            return value

    async def close(self) -> None:
        self._data.clear()

    async def clear(self) -> None:
        await self.close()


__all__ = ["MemoryCache"]
