"""CORS 中间件（纯 ASGI，自研）。

只做浏览器需要的最小子集：预检 + 实际请求的响应头 + `Vary: Origin`。
通配 `*` 与 `allow_credentials=True` 互斥（浏览器规范），启动期已由 Settings 拒绝生产通配。
"""

from __future__ import annotations

from collections.abc import Sequence

from swiftapi.core.http.types import ASGIApp, Message, Receive, Scope, Send

_SIMPLE_METHODS = ("GET", "HEAD", "POST")


class CORSMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        *,
        allow_origins: Sequence[str] = (),
        allow_credentials: bool = False,
        allow_methods: Sequence[str] = ("GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"),
        allow_headers: Sequence[str] = ("authorization", "content-type", "x-request-id", "x-tenant-id"),
        max_age: int = 600,
    ) -> None:
        self.app = app
        self.allow_origins = tuple(allow_origins)
        self.allow_credentials = allow_credentials
        self.allow_methods = tuple(allow_methods)
        self.allow_headers = tuple(header.lower() for header in allow_headers)
        self.max_age = max_age

    def _origin_allowed(self, origin: str | None) -> bool:
        if not origin:
            return False
        return "*" in self.allow_origins or origin in self.allow_origins

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not self.allow_origins:
            await self.app(scope, receive, send)
            return

        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        origin = headers.get("origin")
        if not self._origin_allowed(origin):
            await self.app(scope, receive, send)
            return
        assert origin is not None

        is_preflight = (
            scope["method"] == "OPTIONS"
            and "access-control-request-method" in headers
        )
        if is_preflight:
            requested = headers.get("access-control-request-headers", "")
            extra = [h.strip() for h in requested.split(",") if h.strip()]
            await self._preflight(origin, headers, extra, scope, receive, send)
            return

        async def send_with_cors(message: Message) -> None:
            if message["type"] == "http.response.start":
                raw: list[tuple[bytes, bytes]] = message.setdefault("headers", [])
                raw.append((b"access-control-allow-origin", origin.encode()))
                raw.append((b"vary", b"origin"))
                if self.allow_credentials:
                    raw.append((b"access-control-allow-credentials", b"true"))
            await send(message)

        await self.app(scope, receive, send_with_cors)

    async def _preflight(
        self,
        origin: str,
        headers: dict[str, str],
        extra_headers: list[str],
        scope: Scope,
        receive: Receive,
        send: Send,
    ) -> None:
        requested_method = headers.get("access-control-request-method", "")
        allowed = requested_method.upper() in self.allow_methods
        await send(
            {
                "type": "http.response.start",
                "status": 200 if allowed else 403,
                "headers": [
                    (b"access-control-allow-origin", origin.encode()),
                    (b"access-control-allow-methods", ", ".join(self.allow_methods).encode()),
                    (
                        b"access-control-allow-headers",
                        ", ".join([*self.allow_headers, *[h.lower() for h in extra_headers]]).encode(),
                    ),
                    (b"access-control-max-age", str(self.max_age).encode()),
                    (b"vary", b"origin"),
                    (b"content-length", b"0"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": b""})
