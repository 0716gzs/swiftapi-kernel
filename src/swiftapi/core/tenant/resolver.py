"""租户解析：JWT > path > subdomain > header（架构文档 §17.3）。

当前实现覆盖 path / subdomain / header；JWT claim 由 P4 的认证中间件写入
`request.state["tenant_claim"]` 后再优先使用（此处已预留读取）。
"""

from __future__ import annotations

from swiftapi.config.settings import Settings, TenantResolver
from swiftapi.core.http.request import Request
from swiftapi.core.tenant.catalog import TenantCatalog
from swiftapi.core.tenant.context import TenantContext


class TenantResolverService:
    def __init__(self, settings: Settings, catalog: TenantCatalog) -> None:
        self.settings = settings
        self.catalog = catalog

    def resolve(self, request: Request) -> TenantContext | None:
        sources = self.settings.tenant.resolver

        claim = request.state.get("tenant_claim")
        if claim and TenantResolver.JWT in sources:
            return self.catalog.get(str(claim))

        if TenantResolver.PATH in sources:
            # path_prefix 形如 "/t/{tenant}"：取占位符之前的字面量段
            literal = self.settings.tenant.path_prefix.strip("/").split("{")[0].strip("/")
            parts = request.path.strip("/").split("/")
            if literal and parts[0] == literal and len(parts) > 1:
                return self.catalog.get(parts[1])

        if TenantResolver.SUBDOMAIN in sources:
            host = (request.headers.get("host") or "").split(":")[0]
            root = self.settings.tenant.root_domain or ""
            if root and host.endswith(f".{root}"):
                return self.catalog.get(host[: -(len(root) + 1)])

        if TenantResolver.HEADER in sources and self.settings.tenant.trust_header:
            slug = request.headers.get(self.settings.tenant.header_name)
            if slug:
                return self.catalog.get(slug)

        return None


__all__ = ["TenantResolverService"]
