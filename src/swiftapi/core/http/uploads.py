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

from swiftapi.core.errors.base import PayloadTooLarge, UnsupportedMediaType, UploadRejected
from swiftapi.core.http.multipart import is_multipart, read_multipart
from swiftapi.core.http.multipart_stream import spool_multipart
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
    spool: Path,
    target: Path,
    digest: str,
    scanner: ScanHook | None,
    scan_timeout_s: float | None,
) -> None:
    """扫描 → 原子改名；任何异常都删掉临时文件。"""
    try:
        if scanner is not None:
            if scan_timeout_s is not None:
                try:
                    await asyncio.wait_for(scanner(spool), timeout=scan_timeout_s)
                except TimeoutError as exc:
                    raise UploadRejected(f"文件扫描超时（{scan_timeout_s}s）") from exc
            else:
                await scanner(spool)
        await asyncio.to_thread(spool.replace, target)
    except BaseException:
        await asyncio.to_thread(spool.unlink, missing_ok=True)
        raise


async def _save_multipart_streaming(
    request: Request,
    *,
    raw_type: str,
    directory: Path,
    max_bytes: int,
    max_parts: int,
    allowed_types: frozenset[str] | None,
    randomize_name: bool,
    field_name: str,
    scanner: ScanHook | None,
    scan_timeout_s: float | None,
) -> StoredUpload:
    streamed = await spool_multipart(
        request.iter_chunks(max_bytes=max_bytes),
        content_type=raw_type,
        directory=directory,
        max_part_bytes=max_bytes,
        max_parts=max_parts,
        want_field=field_name,
    )
    if streamed is None:
        raise UnsupportedMediaType("multipart 中没有文件字段（用 file 或 x-filename 指定字段名）")

    content_type = streamed.content_type.split(";")[0].strip().lower()
    if allowed_types is not None and content_type not in allowed_types:
        await asyncio.to_thread(streamed.path.unlink, missing_ok=True)
        raise UnsupportedMediaType(f"不支持的文件类型: {content_type}")

    original = safe_filename(streamed.filename)
    stored_name = f"{uuid.uuid4().hex}{Path(original).suffix}" if randomize_name else original
    target = _resolve_within(directory, directory / stored_name)
    await _finalize(streamed.path, target, streamed.sha256, scanner, scan_timeout_s)
    return StoredUpload(
        path=target,
        filename=original,
        size=streamed.size,
        content_type=content_type,
        sha256=streamed.sha256,
    )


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
    max_parts: int = 10,
    scanner: ScanHook | None = None,
    scan_timeout_s: float | None = None,
) -> StoredUpload:
    """把上传落盘。默认流式写临时文件，`scanner` 通过后原子改名。"""
    raw_type = request.headers.get("content-type") or "application/octet-stream"
    multipart = is_multipart(raw_type)

    directory = (root / tenant_slug) if tenant_slug else root
    directory.mkdir(parents=True, exist_ok=True)

    if multipart and streaming:
        return await _save_multipart_streaming(
            request,
            raw_type=raw_type,
            directory=directory,
            max_bytes=max_bytes,
            max_parts=max_parts,
            allowed_types=allowed_types,
            randomize_name=randomize_name,
            field_name=field_name,
            scanner=scanner,
            scan_timeout_s=scan_timeout_s,
        )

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
    await _finalize(spool, target, digest, scanner, scan_timeout_s)
    return StoredUpload(
        path=target, filename=original, size=size, content_type=content_type, sha256=digest
    )


__all__ = ["ScanHook", "StoredUpload", "safe_filename", "save_upload"]
