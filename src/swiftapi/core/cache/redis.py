"""Redis 缓存：精确 TTL + 原子自增（限流令牌桶的基础）。"""

from __future__ import annotations

from typing import Any

from swiftapi.core.cache.base import TTLPrecision


class RedisCache:
    name = "redis"
    ttl_precision = TTLPrecision.EXACT

    def __init__(self, url: str, *, max_connections: int = 20, client: Any = None) -> None:
        self._client: Any
        if client is not None:
            self._client = client
            return
        try:
            from redis.asyncio import Redis
        except ImportError as exc:  # pragma: no cover - 取决于可选依赖
            raise RuntimeError(
                "cache.backend=redis 需要安装 redis：uv pip install 'swiftapi[cache]'"
            ) from exc
        self._client = Redis.from_url(
            url, max_connections=max_connections, decode_responses=False
        )

    async def get(self, key: str) -> bytes | None:
        value: bytes | None = await self._client.get(key)
        return value

    async def set(self, key: str, value: bytes, ttl_s: int | None = None) -> None:
        await self._client.set(key, value, ex=ttl_s)

    async def delete(self, *keys: str) -> int:
        return int(await self._client.delete(*keys))

    async def incr(self, key: str, ttl_s: int) -> int:
        pipeline = self._client.pipeline()
        pipeline.incr(key)
        pipeline.expire(key, ttl_s, nx=True)
        value, _ = await pipeline.execute()
        return int(value)

    async def close(self) -> None:
        await self._client.aclose()


__all__ = ["RedisCache"]
