"""请求体大小限制（纯 ASGI）。

为什么不用框架内置的 `max_body_size`：Starlette 的 `RequestBodyLimitMiddleware`
在超限时直接返回 `text/plain` 的 413，破坏"所有错误都是 problem+json"的契约。
这里保留自研实现，换取错误格式一致。

策略：
1. 有 `Content-Length` 且超限 → 直接 413，不读 body；
2. 无 `Content-Length`（chunked）→ 包装 receive 计数，超限抛 `PayloadTooLarge`，
   由本中间件捕获后写回 413（此时响应尚未开始，可安全写回）。
"""

from __future__ import annotations

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from swiftapi.core.errors.base import PayloadTooLarge
from swiftapi.core.errors.codes import ErrorCode
from swiftapi.core.errors.problem import build_problem

PROBLEM_MEDIA_TYPE = "application/problem+json"


def _too_large_response(limit: int, instance: str) -> JSONResponse:
    payload = build_problem(
        ErrorCode.PAYLOAD_TOO_LARGE,
        detail=f"请求体超过上限 {limit} 字节",
        instance=instance,
    )
    return JSONResponse(status_code=413, content=payload, media_type=PROBLEM_MEDIA_TYPE)


class BodyLimitMiddleware:
    def __init__(self, app: ASGIApp, *, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        declared = Headers(scope=scope).get("content-length")
        if declared is not None:
            try:
                declared_size = int(declared)
            except ValueError:
                declared_size = 0
            if declared_size > self.max_bytes:
                await _too_large_response(self.max_bytes, scope["path"])(scope, receive, send)
                return

        received = 0
        started = False

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    raise PayloadTooLarge(f"请求体超过上限 {self.max_bytes} 字节")
            return message

        async def guarded_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, guarded_send)
        except PayloadTooLarge:
            if started:  # 响应已开始，无法再改状态码，交给上层兜底
                raise
            await _too_large_response(self.max_bytes, scope["path"])(scope, receive, send)
