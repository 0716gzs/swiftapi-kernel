"""租户目录：slug → TenantContext。

P2 用确定性映射（uuid5）保证可测试；P3 接入 `platform.tenant` 表后替换实现，
接口不变（`TenantCatalog` 协议）。
"""

from __future__ import annotations

from typing import Protocol
from uuid import NAMESPACE_URL, UUID, uuid5

from swiftapi.config.settings import TenantStrategy
from swiftapi.core.tenant.context import TenantContext


class TenantCatalog(Protocol):
    def get(self, slug: str) -> TenantContext | None: ...


class StaticTenantCatalog:
    """演示/测试用：未知租户视为不存在（404），不做"自动创建"。"""

    def __init__(self, strategy: TenantStrategy = TenantStrategy.ROW) -> None:
        self._strategy = strategy
        self._known: dict[str, TenantContext] = {}

    def register(self, slug: str) -> TenantContext:
        context = TenantContext(
            id=uuid5(NAMESPACE_URL, f"swiftapi:tenant:{slug}"),
            slug=slug,
            strategy=self._strategy,
        )
        self._known[slug] = context
        return context

    def get(self, slug: str) -> TenantContext | None:
        return self._known.get(slug)


def tenant_id_for(slug: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"swiftapi:tenant:{slug}")
