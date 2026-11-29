"""应用装配：全项目唯一的 `create_app()` 入口（架构文档 §6.1）。

装配顺序固定：配置 → 日志 → 容器 → 中间件 → 异常处理 → 路由。
任何一步失败都必须在启动期暴露，不做"先跑起来再说"。
"""

from __future__ import annotations

import sys

from swiftapi.app.lifespan import build_lifespan
from swiftapi.app.routers import build_system_router
from swiftapi.config.settings import Settings, SettingsError, load_settings
from swiftapi.core.container import Container, Provider, Scope
from swiftapi.core.db.health import HealthRegistry
from swiftapi.core.errors.handlers import register_exception_handlers
from swiftapi.core.http import App
from swiftapi.core.http.middleware import install_default_middlewares
from swiftapi.core.observability import metrics
from swiftapi.core.observability.logging import configure_logging
from swiftapi.version import __version__


def build_container(settings: Settings) -> Container:
    """注册内核级 provider。业务模块的自有 provider 在 P3 由模块自己注册。"""
    container = Container()
    container.register_value("settings", settings)

    async def _make_health(settings: Settings) -> HealthRegistry:
        registry = HealthRegistry(timeout_s=1.0, cache_ttl_s=5.0)

        async def _check_settings() -> None:
            if not settings.app.name:
                raise RuntimeError("app.name 为空")

        registry.register("settings", _check_settings)
        return registry

    container.register(
        Provider(key="health", factory=_make_health, scope=Scope.SINGLETON, deps=("settings",))
    )
    return container


def build_app(settings: Settings) -> App:
    configure_logging(settings)
    metrics.mark_info(version=__version__, env=settings.app.env.value)

    container = build_container(settings)
    health = HealthRegistry(timeout_s=1.0, cache_ttl_s=5.0)

    async def _check_container() -> None:
        if "settings" not in container:
            raise RuntimeError("容器缺少 settings")

    health.register("container", _check_container)

    app = App(
        title=f"{settings.app.name} API",
        version=__version__,
        description="SwiftAPI —— 异步微服务工程内核",
        openapi_url="/openapi.json",
        lifespan=build_lifespan(settings, container, health),
    )

    app.state.settings = settings
    app.state.container = container
    app.state.health = health

    install_default_middlewares(app, settings)
    register_exception_handlers(app)
    app.include_router(build_system_router(settings, health))
    return app


def create_app(settings: Settings | None = None) -> App:
    """ASGI 入口：`uvicorn --factory swiftapi.app.factory:create_app`。"""
    try:
        resolved = settings or load_settings()
    except SettingsError as exc:
        # 配置非法 → 进程退出，而不是带病运行
        print(str(exc), file=sys.stderr)
        raise SystemExit(1) from exc
    return build_app(resolved)
