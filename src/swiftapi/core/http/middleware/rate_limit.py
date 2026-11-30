"""限流：固定 1s 窗口计数（原子 incr），缓存不可用时回落进程内。

为什么不是严格令牌桶：跨实例的精确令牌桶需要 Redis Lua 脚本；
P4 先用"每秒窗口计数"覆盖突发保护，语义在文档中写明（边界可能双倍放行）。
key 优先级：租户 > 用户 > IP —— 先限大客户整体，再限个人，最后限来源。
"""

from __future__ import annotations

import time

from swiftapi.config.settings import Settings
from swiftapi.core.cache.base import CacheBackend
from swiftapi.core.cache.null import NullCache
from swiftapi.core.errors.codes import ErrorCode
from swiftapi.core.errors.handlers import problem_response
from swiftapi.core.http.request import Request
from swiftapi.core.http.types import ASGIApp, Receive, Scope, Send
from swiftapi.core.observability.logging import get_logger
from swiftapi.core.security.principal import Principal

logger = get_logger("swiftapi.rate_limit")


class RateLimitMiddleware:
    def __init__(self, app: ASGIApp, *, settings: Settings, cache: CacheBackend) -> None:
        self.app = app
        self.settings = settings
        self.cache = cache
        self._local: dict[str, tuple[int, int]] = {}
        if isinstance(cache, NullCache) and settings.server.workers > 1:
            # 进程内计数在多 worker 下会被放大 N 倍（N = worker 数）
            logger.warning(
                "rate_limit.per_process_counter",
                workers=settings.server.workers,
                hint="多进程部署请启用共享缓存（cache.backend=redis），否则实际配额 = rps × workers",
            )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not self.settings.security.rate_limit.enabled:
            await self.app(scope, receive, send)
            return

        request = Request(scope, receive)
        identity, limit = self._identity_and_limit(request)
        if limit <= 0:
            await self.app(scope, receive, send)
            return

        window = int(time.time())
        key = f"rl:{identity}:{window}"
        count = await self._increment(key, window)
        if count > limit:
            response = problem_response(
                ErrorCode.RATE_LIMITED,
                detail=f"超出配额 {limit}/s（{identity}）",
                instance=request.path,
                headers={"Retry-After": "1"},
            )
            await response(scope, receive, send)
            return

        await self.app(scope, receive, send)

    def _identity_and_limit(self, request: Request) -> tuple[str, int]:
        limits = self.settings.security.rate_limit
        # 只信任已解析的租户（中间件顺序保证 tenant 已就绪）；
        # 绝不能直接读 X-Tenant-Id —— 攻击者换头就是一个新桶。
        context = request.state.get("tenant")
        tenant_slug = getattr(context, "slug", None) or request.state.get("tenant_claim")
        if tenant_slug:
            return f"t:{tenant_slug}", limits.tenant_rps

        principal = request.state.get("principal")
        if isinstance(principal, Principal):
            return f"u:{principal.subject}", limits.user_rps

        client = request.client
        return f"ip:{client[0] if client else 'unknown'}", limits.ip_rps

    async def _increment(self, key: str, window: int) -> int:
        if isinstance(self.cache, NullCache):
            # 缓存关闭时不能调 NullCache.incr（它恒返回 1，限流会静默失效）
            return self._local_increment(key, window)
        try:
            return await self.cache.incr(key, ttl_s=2)
        except Exception:
            # 缓存不可用：降级为进程内计数（宁有限流也不放行洪水）
            return self._local_increment(key, window)

    def _local_increment(self, key: str, window: int) -> int:
        current_window, count = self._local.get(key, (window, 0))
        if current_window != window:
            count = 0
        count += 1
        self._local[key] = (window, count)
        if len(self._local) > 10_000:
            # 粗暴但安全的兜底：内存不能被键撑爆
            self._local.clear()
        return count


__all__ = ["RateLimitMiddleware"]
