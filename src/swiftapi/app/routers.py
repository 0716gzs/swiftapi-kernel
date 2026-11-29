"""系统路由：探针、版本、指标。

这些端点不参与业务契约（`include_in_schema=False`），避免污染 OpenAPI。
"""

from __future__ import annotations

from swiftapi.config.settings import Settings
from swiftapi.core.db.health import HealthRegistry
from swiftapi.core.http import JSONResponse, Response, Router
from swiftapi.core.observability import metrics
from swiftapi.version import __version__


def build_system_router(settings: Settings, health: HealthRegistry) -> Router:
    router = Router(tags=("system",))

    @router.get("/livez", include_in_schema=False)
    async def livez() -> dict[str, str]:
        """进程存活：不查任何外部依赖。"""
        return {"status": "ok"}

    @router.get("/readyz", include_in_schema=False)
    async def readyz() -> Response:
        """就绪：依赖检查（带超时与缓存），失败返回 503。"""
        results = await health.run()
        healthy = all(item.healthy for item in results)
        payload = {
            "status": "ok" if healthy else "degraded",
            "version": __version__,
            "checks": [
                {
                    "name": item.name,
                    "healthy": item.healthy,
                    "latency_ms": item.latency_ms,
                    **({"detail": item.detail} if item.detail else {}),
                }
                for item in results
            ],
        }
        return JSONResponse(payload, status_code=200 if healthy else 503)

    @router.get("/version", summary="服务版本")
    async def version() -> dict[str, str]:
        return {
            "name": settings.app.name,
            "version": __version__,
            "env": settings.app.env.value,
        }

    if settings.observability.metrics_enabled:

        @router.get(settings.observability.metrics_path, include_in_schema=False)
        async def prometheus_metrics() -> Response:
            body, content_type = metrics.render_metrics()
            return Response(body, media_type=content_type)

    return router
