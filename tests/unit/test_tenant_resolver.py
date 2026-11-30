"""租户解析：jwt > path > subdomain > header（架构文档 §17.3）。"""

from __future__ import annotations

from swiftapi.config.settings import Settings
from swiftapi.core.http.request import Request
from swiftapi.core.tenant.catalog import StaticTenantCatalog
from swiftapi.core.tenant.resolver import TenantResolverService


def _settings(**tenant) -> Settings:
    base = {"enabled": True, "resolver": ["jwt", "path", "header"], "trust_header": True}
    base.update(tenant)
    return Settings(app={"env": "test"}, tenant=base, docs={"enabled": False})


def _request(path: str = "/", headers: dict[str, str] | None = None, state: dict | None = None):
    scope = {
        "type": "http",
        "method": "GET",
        "path": path,
        "headers": [(k.encode(), v.encode()) for k, v in (headers or {}).items()],
        "query_string": b"",
        "state": state or {},
    }
    return Request(scope, _empty_receive)


async def _empty_receive():
    return {"type": "http.request", "body": b""}


def _resolver(**tenant) -> tuple[TenantResolverService, StaticTenantCatalog]:
    catalog = StaticTenantCatalog()
    catalog.register("acme")
    catalog.register("beta")
    return TenantResolverService(_settings(**tenant), catalog), catalog


def test_header_resolution() -> None:
    resolver, _ = _resolver()
    context = resolver.resolve(_request("/", {"x-tenant-id": "acme"}))
    assert context is not None and context.slug == "acme"


def test_path_resolution_beats_header() -> None:
    resolver, _ = _resolver()
    context = resolver.resolve(_request("/t/beta/users", {"x-tenant-id": "acme"}))
    assert context is not None and context.slug == "beta"


def test_subdomain_resolution() -> None:
    resolver, _ = _resolver(
        resolver=["jwt", "path", "subdomain", "header"], root_domain="example.com"
    )
    context = resolver.resolve(_request("/", {"host": "acme.example.com:8000"}))
    assert context is not None and context.slug == "acme"


def test_jwt_claim_wins() -> None:
    resolver, _ = _resolver()
    request = _request("/t/beta/users", {"x-tenant-id": "beta"}, {"tenant_claim": "acme"})
    context = resolver.resolve(request)
    assert context is not None and context.slug == "acme"


def test_unknown_tenant_returns_none() -> None:
    resolver, _ = _resolver()
    assert resolver.resolve(_request("/", {"x-tenant-id": "nope"})) is None
    assert resolver.resolve(_request("/")) is None


def test_disabled_source_is_ignored() -> None:
    resolver, _ = _resolver(resolver=["header"])
    assert resolver.resolve(_request("/t/acme/users")) is None


def test_current_tenant_id_falls_back_to_default() -> None:
    from uuid import UUID

    from swiftapi.config.constants import DEFAULT_TENANT_ID
    from swiftapi.core.errors.base import TenantRequired
    from swiftapi.core.tenant.context import (
        TenantContext,
        bind_tenant,
        current_tenant_id,
        require_tenant,
        reset_tenant,
    )

    assert current_tenant_id() == DEFAULT_TENANT_ID

    context = TenantContext(id=UUID(int=7), slug="acme")
    token = bind_tenant(context)
    try:
        assert current_tenant_id() == UUID(int=7)
        assert require_tenant().slug == "acme"
    finally:
        reset_tenant(token)

    import pytest

    with pytest.raises(TenantRequired):
        require_tenant()
