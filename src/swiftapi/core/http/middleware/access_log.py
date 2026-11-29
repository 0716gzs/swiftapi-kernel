"""结构化访问日志（纯 ASGI，最内层）。

字段固定：method / path / route / status / duration_ms / trace_id / request_id。
trace_id 与 request_id 由 context 注入，这里不重复传参。
"""

from __future__ import annotations

import time

import structlog

from swiftapi.core.http.types import ASGIApp, Message, Receive, Scope, Send

logger = structlog.get_logger("swiftapi.access")

_NOISY_PATHS = frozenset({"/livez", "/readyz", "/metrics", "/favicon.ico"})


class AccessLogMiddleware:
    def __init__(self, app: ASGIApp, *, enabled: bool = True) -> None:
        self.app = app
        self.enabled = enabled

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not self.enabled or scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = time.perf_counter()
        status = 500

        async def send_capture(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
            await send(message)

        try:
            await self.app(scope, receive, send_capture)
        finally:
            duration_ms = round((time.perf_counter() - started) * 1000, 3)
            route = scope.get("route")
            route_path = getattr(route, "path", None) or scope.get("path", "-")
            path = scope.get("path", "-")
            emit = logger.debug if path in _NOISY_PATHS and status < 400 else logger.info
            if status >= 500:
                emit = logger.error
            emit(
                "http.request",
                method=scope.get("method", "-"),
                path=path,
                route=route_path,
                status=status,
                duration_ms=duration_ms,
                client=(scope.get("client") or ("-", 0))[0],
            )
