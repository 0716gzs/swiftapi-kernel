"""缓存 key 规范：{namespace}:v1:{tenant}:{module}:{entity}:{id}:{variant}

租户维度必须在前缀里——否则 A 租户会读到 B 租户的缓存。
"""

from __future__ import annotations

from swiftapi.core.tenant.context import current_tenant

VERSION = "v1"


def cache_key(module: str, entity: str, ident: str | None = None, variant: str = "default") -> str:
    parts = [VERSION, module, entity]
    if ident:
        parts.append(str(ident))
    parts.append(variant)
    tenant = current_tenant()
    if tenant is not None:
        parts.insert(0, f"t:{tenant.id}")
    return ":".join(parts)


__all__ = ["cache_key"]
