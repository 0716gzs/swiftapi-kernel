"""响应对象：只实现服务端真正需要的几种（JSON / 文本 / HTML / 空）。"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from typing import Any

import orjson

from swiftapi.core.http.types import Message, Receive, Scope, Send


class Response:
    media_type: str = "text/plain; charset=utf-8"

    def __init__(
        self,
        content: bytes | str = b"",
        *,
        status_code: int = 200,
        headers: Mapping[str, str] | None = None,
        media_type: str | None = None,
    ) -> None:
        self.status_code = status_code
        self.body = content.encode("utf-8") if isinstance(content, str) else content
        self._headers = dict(headers or {})
        if media_type is not None:
            self.media_type = media_type

    @property
    def headers(self) -> dict[str, str]:
        headers = {"content-type": self.media_type, "content-length": str(len(self.body))}
        headers.update({k.lower(): v for k, v in self._headers.items()})
        return headers

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        start: Message = {
            "type": "http.response.start",
            "status": self.status_code,
            "headers": [(k.encode("latin-1"), v.encode("latin-1")) for k, v in self.headers.items()],
        }
        await send(start)
        await send({"type": "http.response.body", "body": self.body})


class JSONResponse(Response):
    media_type = "application/json"

    def __init__(
        self,
        content: Any,
        *,
        status_code: int = 200,
        headers: Mapping[str, str] | None = None,
        media_type: str | None = None,
    ) -> None:
        body = orjson.dumps(content, default=str, option=orjson.OPT_NON_STR_KEYS)
        super().__init__(body, status_code=status_code, headers=headers, media_type=media_type)


class PlainTextResponse(Response):
    media_type = "text/plain; charset=utf-8"

    def __init__(
        self,
        content: str = "",
        *,
        status_code: int = 200,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(content, status_code=status_code, headers=headers)


class HTMLResponse(Response):
    media_type = "text/html; charset=utf-8"

    def __init__(
        self,
        content: str = "",
        *,
        status_code: int = 200,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(content, status_code=status_code, headers=headers)


class StreamingResponse(Response):
    """流式响应：SSE / 大文件 / 长列表导出。

    与 `Response` 的区别：不预计算 content-length，分块 send，支持客户端提前断开。
    """

    def __init__(
        self,
        content: AsyncIterator[bytes],
        *,
        status_code: int = 200,
        headers: Mapping[str, str] | None = None,
        media_type: str = "application/octet-stream",
    ) -> None:
        super().__init__(b"", status_code=status_code, headers=headers, media_type=media_type)
        self.body_iterator = content

    @property
    def headers(self) -> dict[str, str]:
        headers = {"content-type": self.media_type}
        headers.update({k.lower(): v for k, v in self._headers.items()})
        return headers

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await send(
            {
                "type": "http.response.start",
                "status": self.status_code,
                "headers": [
                    (k.encode("latin-1"), v.encode("latin-1")) for k, v in self.headers.items()
                ],
            }
        )
        async for chunk in self.body_iterator:
            await send({"type": "http.response.body", "body": chunk, "more_body": True})
        await send({"type": "http.response.body", "body": b""})


class NoContentResponse(Response):
    def __init__(self, *, status_code: int = 204) -> None:
        super().__init__(b"", status_code=status_code)
