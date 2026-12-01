"""启动/关闭编排（架构文档 §26）。

顺序原则：
- 启动：先校验依赖图，再置 ready，最后打启动摘要；
- 关闭：先置 not-ready（摘流量），再等/关资源，最后退出。
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import TYPE_CHECKING

from swiftapi.config.settings import Settings
from swiftapi.core.admin.maintenance import prune_throttle_once, throttle_prune_loop
from swiftapi.core.container import Container, RequestScope
from swiftapi.core.db.health import HealthRegistry
from swiftapi.core.observability.archive import LogArchiver
from swiftapi.core.observability.logging import get_logger
from swiftapi.version import __version__

if TYPE_CHECKING:  # pragma: no cover
    from swiftapi.core.http.app import App

logger = get_logger("swiftapi.lifecycle")

Lifespan = Callable[["App"], AbstractAsyncContextManager[None]]


def build_lifespan(
    settings: Settings,
    container: Container,
    health: HealthRegistry,
) -> Lifespan:
    @asynccontextmanager
    async def lifespan(app: App) -> AsyncIterator[None]:
        # 1) 依赖图校验：缺失/环/作用域倒挂 → 直接拒绝启动
        container.seal()
        # 1.5) 解析单例（引擎不建连接，但确保关闭时能 dispose）
        if "database" in container:
            await container.resolve("database", RequestScope())
        # 2) 就绪
        app.state.ready = True
        logger.info(
            "app.started",
            version=__version__,
            env=settings.app.env.value,
            config=settings.redacted_summary(),
        )
        prune_task: asyncio.Task[None] | None = None
        if settings.admin.enabled and settings.admin.throttle_prune_enabled:
            database = getattr(app.state, "database", None)
            if database is not None:
                # 启动补一次（上次停机错过的清理），之后按周期跑
                await prune_throttle_once(database, settings)
                prune_task = asyncio.create_task(throttle_prune_loop(database, settings))

        archive_task: asyncio.Task[None] | None = None
        if settings.observability.log_archive_enabled:
            archiver = LogArchiver(settings)
            # 启动时先补一次（上次停机错过的周期），再按周期后台跑
            await asyncio.to_thread(archiver.archive_if_due)
            archive_task = asyncio.create_task(_archive_loop(archiver))

        try:
            yield
        finally:
            if prune_task is not None:
                prune_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await prune_task
            if archive_task is not None:
                archive_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await archive_task
            # 3) 优雅停机：先摘流量 → 等在飞请求 → 释放资源
            drain_started = time.monotonic()
            app.begin_drain()
            app.state.ready = False
            timeout = settings.server.graceful_shutdown_timeout_s
            idle = await app.wait_idle(timeout)
            if not idle:
                logger.warning("shutdown.forced", active=app.active_requests, timeout_s=timeout)
            health.invalidate()
            cache = getattr(app.state, "cache", None)
            if cache is not None:
                await cache.close()
            bus = getattr(app.state, "bus", None)
            if bus is not None:
                await bus.close()
            outbound = getattr(app.state, "outbound", None)
            if outbound is not None:
                await outbound.aclose()
            await container.aclose()
            logger.info(
                "app.stopped",
                version=__version__,
                drain_ms=round((time.monotonic() - drain_started) * 1000, 3),
            )

    return lifespan


async def _archive_loop(archiver: LogArchiver) -> None:
    """按 `log_archive_interval_days` 周期归档；异常只记日志，不退出循环。"""
    interval = archiver.interval.total_seconds()
    while True:
        await asyncio.sleep(interval)
        await asyncio.to_thread(archiver.archive_if_due)
