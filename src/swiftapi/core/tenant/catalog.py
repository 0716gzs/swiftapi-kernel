"""租户目录：slug → TenantContext。

P2 用确定性映射（uuid5）保证可测试；P3 接入 `platform.tenant` 表后替换实现，
接口不变（`TenantCatalog` 协议）。
"""

from __future__ import annotations

import re
from typing import Protocol
from uuid import NAMESPACE_URL, UUID, uuid5

from swiftapi.config.settings import TenantStrategy
from swiftapi.core.tenant.context import TenantContext


class TenantCatalog(Protocol):
    def get(self, slug: str) -> TenantContext | None: ...


_SCHEMA_SAFE = re.compile(r"[^a-z0-9_]+")


def _schema_name(slug: str, prefix: str) -> str:
    safe = _SCHEMA_SAFE.sub("_", slug.lower()).strip("_") or "tenant"
    return f"{prefix}{safe}"[:63]


class StaticTenantCatalog:
    """演示/测试用：未知租户视为不存在（404），不做"自动创建"。

    `schema` / `database` 策略下，租户的物理位置在注册时确定：
    - schema：`schema_prefix + slug`（PostgreSQL schema）；
    - database：`database_url_template` 里的 `{tenant}` 替换（每个租户一个库）。
    """

    def __init__(
        self,
        strategy: TenantStrategy = TenantStrategy.ROW,
        *,
        schema_prefix: str = "tenant_",
        database_url_template: str | None = None,
    ) -> None:
        self._strategy = strategy
        self._schema_prefix = schema_prefix
        self._database_url_template = database_url_template
        self._known: dict[str, TenantContext] = {}

    @property
    def strategy(self) -> TenantStrategy:
        return self._strategy

    def register(
        self,
        slug: str,
        *,
        schema: str | None = None,
        database_url: str | None = None,
    ) -> TenantContext:
        physical_schema = None
        if self._strategy is TenantStrategy.SCHEMA:
            physical_schema = schema or _schema_name(slug, self._schema_prefix)
        resolved_url = database_url
        if self._strategy is TenantStrategy.DATABASE and resolved_url is None:
            if self._database_url_template is None:
                raise ValueError(
                    "database 级租户隔离需要 tenant.database_url_template，"
                    f"或显式给租户 {slug} 指定 database_url"
                )
            resolved_url = self._database_url_template.replace("{tenant}", slug)
        context = TenantContext(
            id=uuid5(NAMESPACE_URL, f"swiftapi:tenant:{slug}"),
            slug=slug,
            strategy=self._strategy,
            schema=physical_schema,
            database_url=resolved_url,
        )
        self._known[slug] = context
        return context

    def all(self) -> list[TenantContext]:
        return list(self._known.values())

    def get(self, slug: str) -> TenantContext | None:
        return self._known.get(slug)


def tenant_id_for(slug: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"swiftapi:tenant:{slug}")
