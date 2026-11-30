"""请求对象：只暴露业务真正需要的视图（headers / query / path / body / client）。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import parse_qsl, unquote

import orjson

from swiftapi.core.errors.base import PayloadTooLarge
from swiftapi.core.errors.problem import FieldError
from swiftapi.core.errors.validation import RequestValidationError
from swiftapi.core.http.types import Headers, Message, Receive, Scope


class Request:
    __slots__ = ("_body", "_headers", "_query", "_receive", "path_params", "scope", "state")

    def __init__(self, scope: Scope, receive: Receive) -> None:
        self.scope = scope
        self._receive = receive
        self._body: bytes | None = None
        self._headers: Headers | None = None
        self._query: dict[str, str] | None = None
        self.state: dict[str, Any] = scope.setdefault("state", {})
        self.path_params: dict[str, str] = {}

    @property
    def method(self) -> str:
        return str(self.scope.get("method", "GET")).upper()

    @property
    def path(self) -> str:
        return unquote(str(self.scope.get("path", "/")))

    @property
    def http_version(self) -> str:
        return str(self.scope.get("http_version", "1.1"))

    @property
    def headers(self) -> Headers:
        if self._headers is None:
            self._headers = Headers.from_scope(self.scope)
        return self._headers

    @property
    def client(self) -> tuple[str, int] | None:
        client = self.scope.get("client")
        return (str(client[0]), int(client[1])) if client else None

    @property
    def cookies(self) -> dict[str, str]:
        """解析 `Cookie` 头（后台会话用；同名取最后一个，与浏览器行为一致）。"""
        raw = self.headers.get("cookie") or ""
        jar: dict[str, str] = {}
        for part in raw.split(";"):
            name, separator, value = part.strip().partition("=")
            if separator and name:
                jar[name.strip()] = value.strip()
        return jar

    @property
    def query_string(self) -> str:
        raw = self.scope.get("query_string", b"")
        return raw.decode("latin-1") if isinstance(raw, bytes) else str(raw)

    @property
    def query_params(self) -> dict[str, str]:
        """同名参数取第一个值（多值场景用 `query_params_multi`）。结果按请求缓存。"""
        if self._query is None:
            self._query = dict(parse_qsl(self.query_string, keep_blank_values=True))
        return self._query

    @property
    def query_params_multi(self) -> dict[str, list[str]]:
        multi: dict[str, list[str]] = {}
        for key, value in parse_qsl(self.query_string, keep_blank_values=True):
            multi.setdefault(key, []).append(value)
        return multi

    async def body(self) -> bytes:
        if self._body is None:
            chunks: list[bytes] = []
            while True:
                message: Message = await self._receive()
                if message["type"] != "http.request":
                    break
                chunks.append(bytes(message.get("body", b"")))
                if not message.get("more_body", False):
                    break
            self._body = b"".join(chunks)
        return self._body

    async def iter_chunks(self, *, max_bytes: int | None = None) -> AsyncIterator[bytes]:
        """按到达顺序吐 chunk，不整体缓冲（大文件上传用）。

        `max_bytes` 超限立即抛 413 —— 调用方负责清理已写入的临时文件。
        如果 body 已被读过（`body()`），退化为一次性返回缓存。
        """
        if self._body is not None:
            if self._body:
                yield self._body
            return

        total = 0
        while True:
            message: Message = await self._receive()
            if message["type"] != "http.request":
                break
            chunk = bytes(message.get("body", b""))
            if chunk:
                total += len(chunk)
                if max_bytes is not None and total > max_bytes:
                    raise PayloadTooLarge(f"请求体超过上限 {max_bytes} 字节")
                yield chunk
            if not message.get("more_body", False):
                break

    async def form(self) -> dict[str, str]:
        """解析 `application/x-www-form-urlencoded`（管理后台表单用）。"""
        raw = await self.body()
        parsed = parse_qsl(raw.decode("utf-8"), keep_blank_values=True)
        return {key: value for key, value in parsed}

    async def form_multi(self) -> dict[str, list[str]]:
        """保留重复键（批量操作的 `ids` 会用多次）。"""
        raw = await self.body()
        multi: dict[str, list[str]] = {}
        for key, value in parse_qsl(raw.decode("utf-8"), keep_blank_values=True):
            multi.setdefault(key, []).append(value)
        return multi

    async def json(self) -> Any:
        raw = await self.body()
        if not raw:
            raise RequestValidationError(
                [FieldError(loc=["body"], msg="Request body is required", type="missing")]
            )
        try:
            return orjson.loads(raw)
        except orjson.JSONDecodeError as exc:
            raise RequestValidationError(
                [FieldError(loc=["body"], msg=f"Invalid JSON: {exc}", type="json_invalid")]
            ) from exc
