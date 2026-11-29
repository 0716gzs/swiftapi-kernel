"""缓存后端协议：业务只依赖这 5 个方法。"""

from __future__ import annotations

from enum import StrEnum
from typing import Protocol


class TTLPrecision(StrEnum):
    EXACT = "exact"  # Redis / 内存
    EVENTUAL = "eventual"  # Mongo TTL 索引（分钟后过期）


class CacheBackend(Protocol):
    name: str
    ttl_precision: TTLPrecision

    async def get(self, key: str) -> bytes | None: ...

    async def set(self, key: str, value: bytes, ttl_s: int | None = None) -> None: ...

    async def delete(self, *keys: str) -> int: ...

    async def incr(self, key: str, ttl_s: int) -> int: ...

    async def close(self) -> None: ...


__all__ = ["CacheBackend", "TTLPrecision"]
