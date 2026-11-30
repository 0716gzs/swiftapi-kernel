"""multipart/form-data 解析（够用且安全的最小实现）。

为什么自研：内核不引入 Web 框架，`python-multipart` 是额外依赖；
而且上传路径必须自己控制 part 数量 / 单 part / 总量三个上限，否则一个请求就能打满内存。

限制（默认值）：
- 最多 10 个 part；
- 单 part 10MB；
- 总量 20MB；
超限抛 413，类型不对抛 415。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from swiftapi.core.errors.base import PayloadTooLarge, UnsupportedMediaType
from swiftapi.core.http.request import Request

_BOUNDARY = re.compile(r'boundary="?([^";]+)"?', re.I)
_DISPOSITION = re.compile(r'name="([^"]*)"', re.I)
_FILENAME = re.compile(r'filename="([^"]*)"', re.I)

MAX_PARTS = 10
MAX_PART_BYTES = 10 * 1024 * 1024
MAX_TOTAL_BYTES = 20 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class FilePart:
    field: str
    filename: str
    content_type: str
    content: bytes


def _boundary_of(content_type: str) -> str:
    match = _BOUNDARY.search(content_type)
    if not match:
        raise UnsupportedMediaType("multipart 缺少 boundary")
    return match.group(1)


def is_multipart(content_type: str) -> bool:
    return content_type.split(";")[0].strip().lower() == "multipart/form-data"


def parse_multipart(
    body: bytes,
    content_type: str,
    *,
    max_parts: int = MAX_PARTS,
    max_part_bytes: int = MAX_PART_BYTES,
    max_total_bytes: int = MAX_TOTAL_BYTES,
) -> list[FilePart]:
    if len(body) > max_total_bytes:
        raise PayloadTooLarge(f"multipart 总量超过上限 {max_total_bytes} 字节")

    delimiter = b"--" + _boundary_of(content_type).encode()
    parts: list[FilePart] = []

    for chunk in body.split(delimiter)[1:]:
        if chunk.startswith(b"--"):  # 结束标记
            break
        chunk = chunk[2:] if chunk.startswith(b"\r\n") else chunk
        head, separator, content = chunk.partition(b"\r\n\r\n")
        if not separator:
            continue
        if content.endswith(b"\r\n"):
            content = content[:-2]

        if len(content) > max_part_bytes:
            raise PayloadTooLarge(f"单个 part 超过上限 {max_part_bytes} 字节")

        headers = head.decode("utf-8", errors="replace")
        disposition = next(
            (line for line in headers.splitlines() if line.lower().startswith("content-disposition")),
            "",
        )
        filename_match = _FILENAME.search(disposition)
        if not filename_match:
            continue  # 普通表单字段，上传场景忽略

        if len(parts) >= max_parts:
            raise PayloadTooLarge(f"part 数量超过上限 {max_parts}")

        name_match = _DISPOSITION.search(disposition)
        content_type_line = next(
            (line for line in headers.splitlines() if line.lower().startswith("content-type")),
            "",
        )
        parts.append(
            FilePart(
                field=name_match.group(1) if name_match else "",
                filename=filename_match.group(1),
                content_type=(
                    content_type_line.split(":", 1)[1].strip()
                    if content_type_line
                    else "application/octet-stream"
                ),
                content=content,
            )
        )

    return parts


async def read_multipart(request: Request, **kwargs: int) -> list[FilePart]:
    content_type = request.headers.get("content-type") or ""
    if not is_multipart(content_type):
        raise UnsupportedMediaType("需要 multipart/form-data")
    return parse_multipart(await request.body(), content_type, **kwargs)


__all__ = ["FilePart", "is_multipart", "parse_multipart", "read_multipart"]
