"""ASGI 基础类型与 Headers 实现（自研，零框架依赖）。

只依赖 ASGI 规范本身：一个应用就是 `(scope, receive, send) -> None` 的可调用对象。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Iterator, Mapping, MutableMapping
from typing import Any

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


class Headers(Mapping[str, str]):
    """大小写不敏感的只读头部集合（HTTP 头按 RFC 7230 不区分大小写）。"""

    __slots__ = ("_map", "_raw")

    def __init__(self, raw: Iterable[tuple[bytes, bytes]] = ()) -> None:
        self._raw: list[tuple[bytes, bytes]] = list(raw)
        self._map: dict[str, str] = {
            key.decode("latin-1").lower(): value.decode("latin-1") for key, value in self._raw
        }

    @classmethod
    def from_scope(cls, scope: Scope) -> Headers:
        return cls(scope.get("headers") or ())

    def __getitem__(self, key: str) -> str:
        return self._map[key.lower()]

    def __iter__(self) -> Iterator[str]:
        return iter(self._map)

    def __len__(self) -> int:
        return len(self._map)

    def get(self, key: str, default: str | None = None) -> str | None:  # type: ignore[override]
        return self._map.get(key.lower(), default)

    def items(self) -> Iterable[tuple[str, str]]:  # type: ignore[override]
        return self._map.items()

    @property
    def raw(self) -> list[tuple[bytes, bytes]]:
        return list(self._raw)


class MutableHeaders:
    """用于在 `http.response.start` 上增删头部。"""

    __slots__ = ("_message",)

    def __init__(self, message: Message) -> None:
        self._message = message

    @property
    def _headers(self) -> list[tuple[bytes, bytes]]:
        headers: list[tuple[bytes, bytes]] = self._message.setdefault("headers", [])
        return headers

    def _remove(self, key: bytes) -> None:
        self._headers[:] = [(k, v) for k, v in self._headers if k.lower() != key]

    def __setitem__(self, key: str, value: str) -> None:
        encoded = key.lower().encode("latin-1")
        self._remove(encoded)
        self._headers.append((encoded, value.encode("latin-1")))

    def __contains__(self, key: str) -> bool:
        encoded = key.lower().encode("latin-1")
        return any(k.lower() == encoded for k, _ in self._headers)

    def append(self, key: str, value: str) -> None:
        self._headers.append((key.lower().encode("latin-1"), value.encode("latin-1")))

    def get(self, key: str, default: str | None = None) -> str | None:
        encoded = key.lower().encode("latin-1")
        for name, value in self._headers:
            if name.lower() == encoded:
                return value.decode("latin-1")
        return default
