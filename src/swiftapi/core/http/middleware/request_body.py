"""请求体采样日志（默认关）：按比例采样，落盘前脱敏。

为什么要单独一层：请求体只能读一次。这里用 `receive` 旁路复制（不消费、不改写），
业务读不到影响；超过上限只保留前缀，避免大包撑爆日志。
"""

from __future__ import annotations

import random

import orjson
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from swiftapi.config.settings import Settings
from swiftapi.core.observability.logging import get_logger
from swiftapi.core.observability.masking import mask_text, mask_value

logger = get_logger("swiftapi.body")

SILENT_PATHS = frozenset({"/livez", "/readyz", "/metrics", "/openapi.json"})


class RequestBodyLogMiddleware:
    def __init__(self, app: ASGIApp, *, settings: Settings) -> None:
        self.app = app
        self.enabled = settings.observability.log_request_body
        self.ratio = settings.observability.log_request_body_sample_ratio
        self.max_chars = settings.observability.log_request_body_max_chars

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not self.enabled:
            await self.app(scope, receive, send)
            return

        path = str(scope.get("path", ""))
        if path in SILENT_PATHS or random.random() >= self.ratio:
            await self.app(scope, receive, send)
            return

        chunks: list[bytes] = []
        budget = self.max_chars * 4  # 粗略上限：UTF-8 中文按 3~4 字节/字
        captured = 0
        truncated = False

        async def tee() -> Message:
            nonlocal captured, truncated
            message = await receive()
            if message["type"] == "http.request":
                body = message.get("body", b"")
                room = budget - captured
                if room > 0:
                    chunks.append(body[:room])
                    captured += min(len(body), room)
                if len(body) > max(room, 0):
                    truncated = True
            return message

        await self.app(scope, tee, send)

        raw = b"".join(chunks)
        if not raw:
            return
        try:
            parsed = orjson.loads(raw)
            payload: object = mask_value(parsed)
        except orjson.JSONDecodeError:
            payload = mask_text(raw.decode("utf-8", errors="replace"))[: self.max_chars]

        logger.info(
            "http.body",
            method=scope.get("method"),
            path=path,
            content_type=dict(scope.get("headers") or []).get(b"content-type", b"").decode("latin-1"),
            body=payload,
            truncated=truncated,
        )


__all__ = ["SILENT_PATHS", "RequestBodyLogMiddleware"]
