"""安全文件上传：文件名净化、大小限制、类型校验、目录逃逸防护。

为什么框架要提供：客户的典型写法是

    path = root / tenant / request.headers["x-filename"]
    path.write_bytes(await request.body())

一行就有三个洞：`../` 穿越、无大小上限、类型随便写。
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from pathlib import Path

from swiftapi.core.errors.base import PayloadTooLarge, UnsupportedMediaType
from swiftapi.core.http.multipart import is_multipart, read_multipart
from swiftapi.core.http.request import Request

_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")
_RESERVED = {"", ".", "..", "con", "prn", "aux", "nul"}


@dataclass(frozen=True, slots=True)
class StoredUpload:
    path: Path
    filename: str          # 原始文件名（已净化，用于展示）
    size: int
    content_type: str


def safe_filename(raw: str | None, *, fallback: str = "upload.bin", max_length: int = 100) -> str:
    """只保留 basename + 白名单字符，杜绝 `../`、NUL、换行、超长名。"""
    candidate = (raw or "").replace("\\", "/").split("/")[-1]
    candidate = candidate.replace("\x00", "").replace("\r", "").replace("\n", "")
    candidate = _SAFE_NAME.sub("_", candidate).strip("._")
    if candidate.lower() in _RESERVED:
        return fallback
    if not candidate:
        return fallback
    return candidate[:max_length]


def _resolve_within(root: Path, target: Path) -> Path:
    resolved_root = root.resolve()
    resolved = target.resolve()
    if not resolved.is_relative_to(resolved_root):
        raise ValueError(f"非法存储路径（逃逸出 {resolved_root}）")
    return resolved


async def save_upload(
    request: Request,
    *,
    root: Path,
    tenant_slug: str | None = None,
    max_bytes: int = 10 * 1024 * 1024,
    allowed_types: frozenset[str] | None = None,
    randomize_name: bool = True,
    field_name: str = "x-filename",
) -> StoredUpload:
    """把请求体落盘。默认用随机文件名，原始名只用于展示。"""
    raw_type = request.headers.get("content-type") or "application/octet-stream"

    if is_multipart(raw_type):
        parts = await read_multipart(request, max_total_bytes=max_bytes, max_part_bytes=max_bytes)
        selected = [part for part in parts if not field_name or part.field in {field_name, "file"}]
        if not selected:
            raise UnsupportedMediaType("multipart 中没有文件字段（用 file 或 x-filename 指定字段名）")
        part = selected[0]
        body = part.content
        content_type = part.content_type.split(";")[0].strip().lower()
        original = safe_filename(part.filename)
    else:
        content_type = raw_type.split(";")[0].strip().lower()
        body = await request.body()
        original = safe_filename(request.headers.get(field_name))

    if allowed_types is not None and content_type not in allowed_types:
        raise UnsupportedMediaType(f"不支持的文件类型: {content_type}")
    if len(body) > max_bytes:
        raise PayloadTooLarge(f"文件超过上限 {max_bytes} 字节")
    stored_name = f"{uuid.uuid4().hex}{Path(original).suffix}" if randomize_name else original

    directory = (root / tenant_slug) if tenant_slug else root
    directory.mkdir(parents=True, exist_ok=True)
    target = _resolve_within(directory, directory / stored_name)

    with target.open("xb") as handle:
        handle.write(body)

    return StoredUpload(path=target, filename=original, size=len(body), content_type=content_type)


__all__ = ["StoredUpload", "safe_filename", "save_upload"]
