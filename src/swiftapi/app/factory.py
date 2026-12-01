"""应用装配：全项目唯一的 `create_app()` 入口（架构文档 §6.1）。

装配顺序固定：配置 → 日志 → 容器 → 中间件 → 异常处理 → 路由。
任何一步失败都必须在启动期暴露，不做"先跑起来再说"。
"""

from __future__ import annotations

import sys

from swiftapi.app.lifespan import build_lifespan
from swiftapi.app.routers import build_system_router
from swiftapi.config.settings import Settings, SettingsError, load_settings
from swiftapi.core.admin.registry import AdminModel, AdminRegistry
from swiftapi.core.admin.views import build_admin_router
from swiftapi.core.cache.factory import create_cache
from swiftapi.core.container import Container, Provider, Scope
from swiftapi.core.db.engine import Database, create_database, ping
from swiftapi.core.db.health import HealthRegistry
from swiftapi.core.db.tenant_router import TenantDatabaseRouter
from swiftapi.core.db.unit_of_work import UnitOfWork
from swiftapi.core.docs.router import build_docs_router
from swiftapi.core.errors.handlers import register_exception_handlers
from swiftapi.core.http import App, Router
from swiftapi.core.http.middleware import install_default_middlewares
from swiftapi.core.messaging.factory import create_bus
from swiftapi.core.observability import metrics
from swiftapi.core.observability.logging import configure_logging, get_logger
from swiftapi.core.resilience.client import OutboundClient
from swiftapi.core.security.jwt import JwtVerifier
from swiftapi.core.tenant.catalog import StaticTenantCatalog
from swiftapi.core.tenant.isolation import install_tenant_isolation
from swiftapi.core.tenant.resolver import TenantResolverService
from swiftapi.modules.users import router as users_router
from swiftapi.modules.users.model.user import User
from swiftapi.modules.users.schema.user import UserUpdate
from swiftapi.version import __version__


def build_container(
    settings: Settings,
    database: Database,
    tenant_router: TenantDatabaseRouter | None = None,
) -> Container:
    """注册内核级 provider。业务模块的自有 provider 由应用自己注册。"""
    container = Container()
    container.register_value("settings", settings)
    container.register_value("database", database)
    router = tenant_router or TenantDatabaseRouter(database, settings)
    container.register_value("tenant_router", router)

    async def _make_uow(tenant_router: TenantDatabaseRouter) -> UnitOfWork:
        from swiftapi.core.tenant.context import current_tenant

        factory = await tenant_router.session_factory(current_tenant())
        return UnitOfWork(factory)

    container.register(
        Provider(key="uow", factory=_make_uow, scope=Scope.REQUEST, deps=("tenant_router",))
    )
    return container


def _warn_config_mismatches(settings: Settings) -> None:
    """启动时把"配了但不会生效"的组合喊出来——比线上 413 好查得多。"""
    logger = get_logger("swiftapi.config")
    if settings.uploads.enabled and settings.uploads.max_bytes > settings.server.max_request_body_bytes:
        logger.warning(
            "config.upload_exceeds_body_limit",
            upload_max_bytes=settings.uploads.max_bytes,
            body_limit=settings.server.max_request_body_bytes,
            hint="把 server.max_request_body_bytes 调到 >= uploads.max_bytes，否则大文件先被 413",
        )


def build_app(
    settings: Settings,
    *,
    extra_routers: tuple[Router, ...] = (),
    include_builtin_modules: bool = True,
) -> App:
    """装配应用。

    真实项目通常不需要内置示例模块：`include_users=False` + `extra_routers=(...)`。
    （可行性验证发现的第一个 DX 问题：早期版本把 users 写死在工厂里。）
    """
    configure_logging(settings)
    _warn_config_mismatches(settings)
    metrics.mark_info(version=__version__, env=settings.app.env.value)

    database = create_database(settings)
    tenant_router = TenantDatabaseRouter(database, settings)
    container = build_container(settings, database, tenant_router)
    health = HealthRegistry(timeout_s=1.0, cache_ttl_s=5.0)

    async def _check_settings() -> None:
        if not settings.app.name:
            raise RuntimeError("app.name 为空")

    async def _check_container() -> None:
        if "settings" not in container:
            raise RuntimeError("容器缺少 settings")

    async def _check_database() -> None:
        await ping(database)

    health.register("settings", _check_settings)
    health.register("container", _check_container)
    health.register("database", _check_database)
    # 单一实例：容器与 app.state 共享同一个 registry（禁止两处 new）
    container.register_value("health", health)

    app = App(
        title=f"{settings.app.name} API",
        version=__version__,
        description="SwiftAPI —— 异步微服务工程内核",
        openapi_url="/openapi.json",
        lifespan=build_lifespan(settings, container, health),
        container=container,
        request_timeout_s=settings.server.request_timeout_s,
        graceful_shutdown_timeout_s=settings.server.graceful_shutdown_timeout_s,
    )

    app.state.settings = settings
    app.state.database = database
    app.state.tenant_router = tenant_router
    app.state.outbound = OutboundClient.from_settings(settings)
    app.state.container = container
    app.state.health = health

    cache = create_cache(settings)
    bus = create_bus(settings)
    app.state.bus = bus
    container.register_value("bus", bus)
    app.state.cache = cache
    container.register_value("cache", cache)

    verifier = None
    if settings.security.jwt_public_key is not None or settings.security.jwt_private_key is not None:
        verifier = JwtVerifier(settings)

    catalog = StaticTenantCatalog(
        strategy=settings.tenant.strategy,
        schema_prefix=settings.tenant.schema_prefix,
        database_url_template=(
            settings.tenant.database_url_template.get_secret_value()
            if settings.tenant.database_url_template is not None
            else None
        ),
    )
    catalog.register(settings.tenant.default_slug)
    app.state.tenant_catalog = catalog

    install_default_middlewares(
        app,
        settings,
        tenant_resolver=TenantResolverService(settings, catalog)
        if settings.tenant.enabled
        else None,
        auth_verifier=verifier,
        rate_limit_cache=cache,
    )
    install_tenant_isolation()
    register_exception_handlers(app)
    app.include_router(build_system_router(settings, health))
    if include_builtin_modules:
        app.include_router(users_router, prefix="/api/v1")
    for router in extra_routers:
        app.include_router(router, prefix="/api/v1")
    if settings.docs.enabled:
        app.include_router(build_docs_router(settings.docs, app.openapi))

    # 后台只要 enabled 就挂载：模型由项目通过 app.state.admin_registry 注册。
    # （内置 users 只在 include_builtin_modules=True 时自动注册，避免示例模块污染真实项目）
    if settings.admin.enabled:
        registry = AdminRegistry()
        if include_builtin_modules:
            registry.register(
                AdminModel(
                    slug="users",
                    model=User,
                    form_schema=UserUpdate,
                    list_fields=("id", "email", "display_name", "status"),
                    search_field="email",
                )
            )
        app.state.admin_registry = registry
        app.include_router(build_admin_router(settings, registry, health=health))
    return app


def create_app(settings: Settings | None = None, settings_module: str | None = None) -> App:
    """ASGI 入口：`uvicorn --factory swiftapi.app.factory:create_app`。"""
    try:
        resolved = settings or load_settings(settings_module)
    except SettingsError as exc:
        # 配置非法 → 进程退出，而不是带病运行
        print(str(exc), file=sys.stderr)
        raise SystemExit(1) from exc
    return build_app(resolved)
