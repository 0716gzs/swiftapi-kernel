"""请求体采样日志（默认关）：按比例采样，落盘前脱敏。

为什么要单独一层：请求体只能读一次。这里用 `receive` 旁路复制（不消费、不改写），
业务读不到影响；超过上限只保留前缀，避免大包撑爆日志。
"""

from __future__ import annotations

import random
import time

import orjson

from swiftapi.config.settings import Settings
from swiftapi.core.http.types import ASGIApp, Message, Receive, Scope, Send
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
        # 预算是集群口径：均摊到副本，至少保留 1 条/分钟（否则等于关闭）
        self.cluster_budget = settings.observability.log_request_body_max_per_minute
        self.replicas = settings.observability.log_request_body_replicas
        self.max_per_minute = (
            0 if self.cluster_budget <= 0 else max(1, self.cluster_budget // self.replicas)
        )
        self.extra_keys = frozenset(key.lower() for key in settings.observability.log_mask_keys)
        # 错峰：多副本不要在同一秒一起重置窗口
        self._window_started = time.monotonic() - random.uniform(0, 60)
        self._window_count = 0
        self._budget_warned = False

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not self.enabled:
            await self.app(scope, receive, send)
            return

        path = str(scope.get("path", ""))
        if path in SILENT_PATHS or random.random() >= self.ratio:
            await self.app(scope, receive, send)
            return

        # 采样预算：高 QPS 下按分钟限流，避免日志把磁盘打满
        if not self._take_budget():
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
            payload: object = mask_value(parsed, extra_keys=self.extra_keys)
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

    def _take_budget(self) -> bool:
        """每分钟最多 `log_request_body_max_per_minute` 条；0 表示不限。"""
        if self.max_per_minute <= 0:
            return True

        now = time.monotonic()
        if now - self._window_started >= 60:
            self._window_started = now
            self._window_count = 0
            self._budget_warned = False

        if self._window_count >= self.max_per_minute:
            if not self._budget_warned:
                logger.warning(
                    "http.body.budget_exceeded",
                    limit_per_minute=self.max_per_minute,
                    cluster_budget=self.cluster_budget,
                    replicas=self.replicas,
                    hint="调大 log_request_body_max_per_minute 或降低采样比例",
                )
                self._budget_warned = True
            return False

        self._window_count += 1
        return True


__all__ = ["SILENT_PATHS", "RequestBodyLogMiddleware"]
