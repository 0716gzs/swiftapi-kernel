"""安全文件上传：流式落盘 + 文件名净化 + 大小/类型限制 + 病毒扫描钩子。

客户的典型写法

    path = root / tenant / request.headers["x-filename"]
    path.write_bytes(await request.body())

一次踩三个坑：`../` 穿越、全量读进内存、类型随便写。
这里默认流式写临时文件，扫描通过后再原子改名——失败不留残file。
"""

from __future__ import annotations

import asyncio
import hashlib
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from swiftapi.core.errors.base import PayloadTooLarge, UnsupportedMediaType
from swiftapi.core.http.multipart import is_multipart, read_multipart
from swiftapi.core.http.request import Request

_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")
_RESERVED = {"", ".", "..", "con", "prn", "aux", "nul"}

#: 扫描钩子：拿到临时文件路径，抛异常即拒绝（例如检测到病毒）
ScanHook = Callable[[Path], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class StoredUpload:
    path: Path
    filename: str          # 原始文件名（已净化，仅用于展示）
    size: int
    content_type: str
    sha256: str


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


def _spool_path(directory: Path) -> Path:
    return directory / f".upload-{uuid.uuid4().hex}.part"


async def _finalize(
    spool: Path, target: Path, digest: str, scanner: ScanHook | None
) -> None:
    """扫描 → 原子改名；任何异常都删掉临时文件。"""
    try:
        if scanner is not None:
            await scanner(spool)
        await asyncio.to_thread(spool.replace, target)
    except BaseException:
        await asyncio.to_thread(spool.unlink, missing_ok=True)
        raise


async def save_upload(
    request: Request,
    *,
    root: Path,
    tenant_slug: str | None = None,
    max_bytes: int = 10 * 1024 * 1024,
    allowed_types: frozenset[str] | None = None,
    randomize_name: bool = True,
    field_name: str = "x-filename",
    streaming: bool = True,
    scanner: ScanHook | None = None,
) -> StoredUpload:
    """把上传落盘。默认流式写临时文件，`scanner` 通过后原子改名。"""
    raw_type = request.headers.get("content-type") or "application/octet-stream"
    multipart = is_multipart(raw_type)

    if multipart:
        parts = await read_multipart(request, max_total_bytes=max_bytes, max_part_bytes=max_bytes)
        selected = [part for part in parts if not field_name or part.field in {field_name, "file"}]
        if not selected:
            raise UnsupportedMediaType("multipart 中没有文件字段（用 file 或 x-filename 指定字段名）")
        part = selected[0]
        content_type = part.content_type.split(";")[0].strip().lower()
        original = safe_filename(part.filename)
        chunks: list[bytes] | None = [part.content]
    else:
        content_type = raw_type.split(";")[0].strip().lower()
        original = safe_filename(request.headers.get(field_name))
        chunks = None

    if allowed_types is not None and content_type not in allowed_types:
        raise UnsupportedMediaType(f"不支持的文件类型: {content_type}")

    stored_name = f"{uuid.uuid4().hex}{Path(original).suffix}" if randomize_name else original
    directory = (root / tenant_slug) if tenant_slug else root
    directory.mkdir(parents=True, exist_ok=True)
    target = _resolve_within(directory, directory / stored_name)
    spool = _spool_path(directory)

    hasher = hashlib.sha256()
    size = 0
    try:
        with spool.open("xb") as handle:
            if chunks is not None:
                for chunk in chunks:
                    size += len(chunk)
                    if size > max_bytes:
                        raise PayloadTooLarge(f"文件超过上限 {max_bytes} 字节")
                    hasher.update(chunk)
                    handle.write(chunk)
            elif streaming:
                async for chunk in request.iter_chunks(max_bytes=max_bytes):
                    size += len(chunk)
                    hasher.update(chunk)
                    handle.write(chunk)
            else:
                body = await request.body()
                if len(body) > max_bytes:
                    raise PayloadTooLarge(f"文件超过上限 {max_bytes} 字节")
                size = len(body)
                hasher.update(body)
                handle.write(body)
    except BaseException:
        await asyncio.to_thread(spool.unlink, missing_ok=True)
        raise

    digest = hasher.hexdigest()
    await _finalize(spool, target, digest, scanner)
    return StoredUpload(
        path=target, filename=original, size=size, content_type=content_type, sha256=digest
    )


__all__ = ["ScanHook", "StoredUpload", "safe_filename", "save_upload"]
