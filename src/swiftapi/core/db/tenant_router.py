"""租户物理隔离：按租户 context 选择数据库引擎/会话工厂。

支持三种策略：
- `row`：所有租户共用数据库（默认，查询自动带 tenant_id）；
- `schema`：PostgreSQL 每租户一个 schema，连接 `search_path` 指向该 schema；
- `database`：每租户一个数据库，连接串来自租户目录。

注意：`schema`/`database` 的租户库/schema 必须先用迁移命令建好：
    swiftapi db upgrade --dir migrations --database-url <tenant-url>
    swiftapi db upgrade --dir migrations --tenant-schema <schema>
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from swiftapi.config.settings import Settings
from swiftapi.core.db.engine import Database, create_engine_for
from swiftapi.core.tenant.context import TenantContext


class TenantRoutingError(RuntimeError):
    """租户物理位置缺失/方言不一致。"""


class TenantDatabaseRouter:
    def __init__(self, database: Database, settings: Settings) -> None:
        self.database = database
        self.settings = settings
        self._engines: dict[str, AsyncEngine] = {}
        self._factories: dict[str, async_sessionmaker[AsyncSession]] = {}
        self._lock = asyncio.Lock()

    @property
    def main_factory(self) -> async_sessionmaker[AsyncSession]:
        return self.database.session_factory

    async def session_factory(
        self, context: TenantContext | None
    ) -> async_sessionmaker[AsyncSession]:
        if context is None or context.is_row:
            return self.main_factory

        if context.is_schema:
            if not context.schema:
                raise TenantRoutingError(f"租户 {context.slug} 缺少 schema")
            key = f"schema:{context.schema}"
            return await self._factory(
                key,
                lambda: create_engine_for(
                    str(self.settings.database.url.get_secret_value()),
                    self.settings,
                    connect_args={"server_settings": {"search_path": f'"{context.schema}",public'}},
                    pool_size=self.settings.tenant.pool_size_per_tenant,
                ),
            )

        if context.is_database:
            if not context.database_url:
                raise TenantRoutingError(f"租户 {context.slug} 缺少 database_url")
            if not context.database_url.startswith(f"{self.settings.database.dialect}+"):
                raise TenantRoutingError(
                    f"租户 {context.slug} 的库方言与主库不一致：{context.database_url.split(':', 1)[0]}"
                )
            key = f"database:{context.database_url}"
            return await self._factory(
                key,
                lambda: create_engine_for(
                    context.database_url or "",
                    self.settings,
                    pool_size=self.settings.tenant.pool_size_per_tenant,
                ),
            )

        raise TenantRoutingError(f"未知租户策略: {context.strategy}")

    async def _factory(
        self, key: str, engine_factory: Callable[[], AsyncEngine]
    ) -> async_sessionmaker[AsyncSession]:
        async with self._lock:
            cached = self._factories.get(key)
            if cached is not None:
                return cached
            if len(self._engines) >= self.settings.tenant.max_pools:
                raise TenantRoutingError(
                    f"租户连接池数量超过 tenant.max_pools={self.settings.tenant.max_pools}；"
                    "请调大上限或缩短租户目录缓存"
                )
            engine = engine_factory()
            factory = async_sessionmaker(
                bind=engine,
                class_=AsyncSession,
                expire_on_commit=False,
                autoflush=False,
                info={"swiftapi_wrote": False},
            )
            self._engines[key] = engine
            self._factories[key] = factory
            return factory

    async def aclose(self) -> None:
        for engine in self._engines.values():
            await engine.dispose()
        self._engines.clear()
        self._factories.clear()

    def describe(self) -> dict[str, int]:
        return {"tenant_engines": len(self._engines)}


__all__ = ["TenantDatabaseRouter", "TenantRoutingError"]
