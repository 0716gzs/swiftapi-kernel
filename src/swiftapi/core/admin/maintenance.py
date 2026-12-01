"""后台维护任务：定时清理登录节流表。

为什么放进程内而不是只给 cron：
- 部署面更小（容器/无 cron 的环境也能跑）；
- 多副本下每个副本各跑一次也无害——删除是幂等的（条件是"封禁已结束 + 窗口过期"）。
"""

from __future__ import annotations

import asyncio

from swiftapi.config.settings import Settings
from swiftapi.core.admin.accounts import prune_login_throttle
from swiftapi.core.db.engine import Database
from swiftapi.core.observability.logging import get_logger

logger = get_logger("swiftapi.admin")


async def prune_throttle_once(database: Database, settings: Settings) -> int:
    try:
        async with database.session_factory() as session:
            removed = await prune_login_throttle(
                session, older_than_s=settings.admin.throttle_retention_s
            )
            await session.commit()
    except Exception as exc:  # 维护任务失败不能影响服务
        logger.warning("admin.throttle_prune_failed", error=str(exc))
        return 0
    if removed:
        logger.info("admin.throttle_pruned", removed=removed)
    return removed


async def throttle_prune_loop(database: Database, settings: Settings) -> None:
    while True:
        await asyncio.sleep(settings.admin.throttle_prune_interval_s)
        await prune_throttle_once(database, settings)


__all__ = ["prune_throttle_once", "throttle_prune_loop"]
