"""访问日志中间件示例：方法 / 路径 / 状态码 / 耗时。

装配（`main.py` 的 create_app 里，必须在首次请求前）：

    from __PROJECT__.middleware.access_log import AccessLogMiddleware
    app.add_middleware(AccessLogMiddleware)

注意：内核自带的结构化访问日志已覆盖大部分场景，这里演示的是
"项目想要自己的口径（比如按业务打点）"时怎么写。
"""

from __future__ import annotations

import time

from swiftapi.core.http.types import ASGIApp, Message, Receive, Scope, Send
from swiftapi.core.observability.logging import get_logger

logger = get_logger("access")


class AccessLogMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = time.perf_counter()
        status = 0

        async def send_wrapper(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
            await send(message)

        await self.app(scope, receive, send_wrapper)
        logger.info(
            "access",
            method=scope["method"],
            path=scope["path"],
            status=status,
            duration_ms=round((time.perf_counter() - started) * 1000, 2),
        )
