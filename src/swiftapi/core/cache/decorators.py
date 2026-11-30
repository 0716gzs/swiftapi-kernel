"""读穿缓存 + 单飞（singleflight），防止缓存击穿。"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import TypeVar

from swiftapi.core.cache.base import CacheBackend

T = TypeVar("T")

_inflight: dict[str, asyncio.Future[bytes]] = {}


async def cached(
    cache: CacheBackend,
    key: str,
    loader: Callable[[], Awaitable[bytes]],
    *,
    ttl_s: int | None = None,
) -> bytes:
    """缓存命中直接返回；未命中时**同一 key 只允许一次回源**。"""
    hit = await cache.get(key)
    if hit is not None:
        return hit

    existing = _inflight.get(key)
    if existing is not None:
        return await existing

    loop = asyncio.get_running_loop()
    future: asyncio.Future[bytes] = loop.create_future()
    _inflight[key] = future
    try:
        value = await loader()
        await cache.set(key, value, ttl_s)
        if not future.done():
            future.set_result(value)
        return value
    except BaseException as exc:
        if not future.done():
            future.set_exception(exc)
            # 标记为已取回：没有跟随者时避免 "Future exception was never retrieved"
            future.exception()
        raise
    finally:
        _inflight.pop(key, None)


__all__ = ["cached"]
