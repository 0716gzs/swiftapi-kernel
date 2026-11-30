"""流式上传：分块落盘、总量截断、扫描钩子、临时文件清理。"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from swiftapi.core.errors.base import PayloadTooLarge, UploadRejected
from swiftapi.core.http.request import Request
from swiftapi.core.http.uploads import save_upload


def _request(chunks: list[bytes], *, content_type: str = "application/octet-stream") -> Request:
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/upload",
        "headers": [
            (b"content-type", content_type.encode()),
            (b"x-filename", b"data.bin"),
        ],
        "query_string": b"",
    }
    queue = list(chunks)

    async def receive():
        if not queue:
            return {"type": "http.disconnect"}
        chunk = queue.pop(0)
        return {"type": "http.request", "body": chunk, "more_body": bool(queue)}

    return Request(scope, receive)


def _spools(directory: Path) -> list[Path]:
    return list(directory.glob(".upload-*.part"))


async def test_streaming_writes_chunks_without_buffering(tmp_path: Path) -> None:
    chunks = [b"abc", b"defg", b"hijkl"]
    request = _request(chunks)

    stored = await save_upload(request, root=tmp_path / "files", tenant_slug="acme")

    assert stored.path.read_bytes() == b"abcdefghijkl"
    assert stored.size == 12
    assert stored.sha256 == hashlib.sha256(b"abcdefghijkl").hexdigest()
    assert request._body is None, "流式路径不应把 body 缓存在内存"
    assert _spools(tmp_path / "files" / "acme") == []


async def test_streaming_aborts_when_over_limit(tmp_path: Path) -> None:
    request = _request([b"x" * 4, b"y" * 4])

    with pytest.raises(PayloadTooLarge):
        await save_upload(request, root=tmp_path / "files", max_bytes=5)

    assert _spools(tmp_path / "files") == [], "超限后必须清理临时文件"
    assert list((tmp_path / "files").glob("*.bin")) == []


async def test_scanner_rejection_removes_file(tmp_path: Path) -> None:
    async def infected(path: Path) -> None:
        raise UploadRejected("检测到恶意内容")

    request = _request([b"MZ..."])

    with pytest.raises(UploadRejected):
        await save_upload(request, root=tmp_path / "files", scanner=infected)

    assert list((tmp_path / "files").glob("*")) == []


async def test_scanner_pass_keeps_file(tmp_path: Path) -> None:
    seen: list[Path] = []

    async def clean(path: Path) -> None:
        seen.append(path)
        assert await __import__("asyncio").to_thread(path.exists)

    request = _request([b"hello"])
    stored = await save_upload(request, root=tmp_path / "files", scanner=clean)

    assert seen and stored.path.exists()
    assert stored.path.read_bytes() == b"hello"


async def test_buffered_mode_still_available(tmp_path: Path) -> None:
    request = _request([b"a", b"b"])
    stored = await save_upload(request, root=tmp_path / "files", streaming=False)
    assert stored.path.read_bytes() == b"ab"
    assert request._body == b"ab"
