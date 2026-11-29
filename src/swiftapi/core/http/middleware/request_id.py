"""请求 ID / Trace ID 中间件（纯 ASGI，最外层）。

- 透传合法的 `X-Request-Id`，否则生成；
- 解析 W3C `traceparent`，保证跨服务链路可串联；
- 响应头回写两个 ID，便于用户报障时直接给出。
"""

from __future__ import annotations

import re

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from swiftapi.config.constants import REQUEST_ID_HEADER, TRACE_ID_HEADER, TRACEPARENT_HEADER
from swiftapi.core.observability.context import bind, current, new_request_id, unbind

_VALID_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")


class RequestIDMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        incoming = headers.get(REQUEST_ID_HEADER)
        request_id = incoming if incoming and _VALID_REQUEST_ID.match(incoming) else new_request_id()

        token = bind(request_id=request_id, traceparent=headers.get(TRACEPARENT_HEADER))
        ctx = current()
        assert ctx is not None  # bind 后必然存在

        async def send_with_ids(message: Message) -> None:
            if message["type"] == "http.response.start":
                mutable = MutableHeaders(scope=message)
                mutable[REQUEST_ID_HEADER] = ctx.request_id
                mutable[TRACE_ID_HEADER] = ctx.trace_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_ids)
        finally:
            unbind(token)
