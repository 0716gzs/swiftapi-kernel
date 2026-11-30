"""流式 multipart 解析：边收边写，不把文件读进内存。

难点是 boundary 可能被切在两个 chunk 之间：这里保留 `len(marker)-1` 的尾巴，
所以任意 chunk 大小都安全（测试用 1/3/7 字节分片覆盖过）。

只处理文件 part（有 filename 的）；普通表单字段跳过但计入 part 数量上限。
"""

from __future__ import annotations

import hashlib
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from swiftapi.core.errors.base import PayloadTooLarge, UnsupportedMediaType

_MAX_HEADER_BYTES = 64 * 1024


@dataclass(frozen=True, slots=True)
class StreamedPart:
    field: str
    filename: str
    content_type: str
    path: Path
    size: int
    sha256: str


@dataclass
class _PartState:
    skip: bool
    field: str = ""
    filename: str = ""
    content_type: str = "application/octet-stream"
    path: Path | None = None
    handle: Any = None
    hasher: Any = None
    size: int = 0

    def close_file(self) -> None:
        if self.handle is not None:
            self.handle.close()
            self.handle = None


def _boundary_bytes(content_type: str) -> bytes:
    from swiftapi.core.http.multipart import _boundary_of

    return _boundary_of(content_type).encode()


def _parse_headers(raw: bytes) -> dict[str, str]:
    headers: dict[str, str] = {}
    for line in raw.decode("utf-8", errors="replace").splitlines():
        if ":" in line:
            key, _, value = line.partition(":")
            headers[key.strip().lower()] = value.strip()
    return headers


def _disposition(headers: dict[str, str]) -> dict[str, str]:
    from swiftapi.core.http.multipart import _DISPOSITION, _FILENAME

    raw = headers.get("content-disposition", "")
    parsed: dict[str, str] = {}
    name = _DISPOSITION.search(raw)
    filename = _FILENAME.search(raw)
    if name:
        parsed["name"] = name.group(1)
    if filename:
        parsed["filename"] = filename.group(1)
    return parsed


def _discard(state: _PartState | None) -> None:
    if state is None:
        return
    state.close_file()
    if state.path is not None:
        state.path.unlink(missing_ok=True)


def _start_part(headers: dict[str, str], directory: Path, want_field: str | None, capture: bool) -> _PartState:
    disposition = _disposition(headers)
    filename = disposition.get("filename")
    if not filename:
        return _PartState(skip=True)
    wanted = want_field is None or disposition.get("name") in {want_field, "file"}
    if not (capture and wanted):
        return _PartState(skip=True)

    from uuid import uuid4

    path = directory / f".upload-{uuid4().hex}.part"
    return _PartState(
        skip=False,
        field=disposition.get("name", ""),
        filename=filename,
        content_type=headers.get("content-type", "application/octet-stream"),
        path=path,
        handle=path.open("xb"),
        hasher=hashlib.sha256(),
    )


def _write(state: _PartState, data: bytes, max_part_bytes: int) -> None:
    if state.skip or not data:
        return
    state.size += len(data)
    if state.size > max_part_bytes:
        raise PayloadTooLarge(f"单个 part 超过上限 {max_part_bytes} 字节")
    assert state.handle is not None and state.hasher is not None
    state.handle.write(data)
    state.hasher.update(data)


async def spool_multipart(  # noqa: C901 - 状态机天生多分支
    chunks: AsyncIterator[bytes],
    *,
    content_type: str,
    directory: Path,
    max_part_bytes: int,
    max_parts: int,
    want_field: str | None = None,
) -> StreamedPart | None:
    """把第一个匹配的文件 part 写到 `directory` 下的临时文件，返回其信息。"""
    delimiter = b"--" + _boundary_bytes(content_type)
    marker = b"\r\n" + delimiter
    buffer = bytearray()
    state = "preamble"
    parts = 0
    current: _PartState | None = None
    result: StreamedPart | None = None

    async for chunk in chunks:
        buffer.extend(chunk)
        while True:
            if state == "preamble":
                index = buffer.find(delimiter)
                if index < 0:
                    if len(buffer) > len(delimiter):
                        del buffer[: len(buffer) - len(delimiter) + 1]
                    break
                del buffer[: index + len(delimiter)]
                state = "after_delim"

            elif state == "after_delim":
                if len(buffer) < 2:
                    break
                if buffer.startswith(b"--"):
                    state = "done"
                    break
                if buffer.startswith(b"\r\n"):
                    del buffer[:2]
                    state = "headers"
                    continue
                raise UnsupportedMediaType("multipart 格式错误（缺少分隔符）")

            elif state == "headers":
                index = buffer.find(b"\r\n\r\n")
                if index < 0:
                    if len(buffer) > _MAX_HEADER_BYTES:
                        raise PayloadTooLarge("multipart part 头过大")
                    break
                headers = _parse_headers(bytes(buffer[:index]))
                del buffer[: index + 4]

                parts += 1
                if parts > max_parts:
                    raise PayloadTooLarge(f"part 数量超过上限 {max_parts}")

                current = _start_part(headers, directory, want_field, capture=result is None)
                state = "body"

            elif state == "body":
                index = buffer.find(marker)
                if index < 0:
                    keep = len(marker) - 1
                    if len(buffer) > keep:
                        if current is not None:
                            _write(current, bytes(buffer[: len(buffer) - keep]), max_part_bytes)
                        del buffer[: len(buffer) - keep]
                    break
                if current is not None:
                    _write(current, bytes(buffer[:index]), max_part_bytes)
                del buffer[: index + len(marker)]

                if current is not None and not current.skip and current.path is not None:
                    current.close_file()
                    assert current.hasher is not None
                    result = StreamedPart(
                        field=current.field,
                        filename=current.filename,
                        content_type=current.content_type,
                        path=current.path,
                        size=current.size,
                        sha256=current.hasher.hexdigest(),
                    )
                current = None
                state = "after_delim"

            elif state == "done":
                break

    if state != "done":
        _discard(current)
        raise UnsupportedMediaType("multipart 请求被截断")

    _discard(current)
    return result


__all__ = ["StreamedPart", "spool_multipart"]
