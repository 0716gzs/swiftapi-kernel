"""耗时与 RED 指标（纯 ASGI）。

route 标签使用**路由模板**（`/api/v1/users/{id}`）而不是实际路径，
否则 Prometheus 标签基数会被用户 ID 打爆。
"""

from __future__ import annotations

import time

from swiftapi.core.http.types import ASGIApp, Message, Receive, Scope, Send
from swiftapi.core.observability import metrics

_STATE_KEY = "swiftapi_timing"


class TimingMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = time.perf_counter()
        metrics.inc_active()
        status = 500

        async def send_capture(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
            await send(message)

        try:
            await self.app(scope, receive, send_capture)
        finally:
            duration = time.perf_counter() - started
            metrics.dec_active()
            route = scope.get("route")
            route_path = getattr(route, "path", None) or scope.get("path", "-")
            method = scope.get("method", "-")
            metrics.observe_request(
                method=method, route=route_path, status=status, duration_s=duration
            )
            scope.setdefault("state", {})[_STATE_KEY] = {
                "duration_ms": round(duration * 1000, 3),
                "status": status,
                "route": route_path,
            }


def read_timing(scope: Scope) -> dict[str, object]:
    state = scope.get("state") or {}
    value = state.get(_STATE_KEY) if isinstance(state, dict) else None
    return value if isinstance(value, dict) else {}
