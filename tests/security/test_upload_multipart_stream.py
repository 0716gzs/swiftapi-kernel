"""流式 multipart：boundary 跨 chunk、截断、数量/大小上限、扫描钩子。"""

from __future__ import annotations

from pathlib import Path

import pytest

from swiftapi.core.errors.base import PayloadTooLarge, UnsupportedMediaType, UploadRejected
from swiftapi.core.http.request import Request
from swiftapi.core.http.uploads import save_upload

BOUNDARY = "----swiftapi-stream"


def _part(filename: str, content: bytes, ctype: str = "text/plain") -> bytes:
    return (
        f"--{BOUNDARY}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        f"Content-Type: {ctype}\r\n\r\n"
    ).encode() + content + b"\r\n"


def _body(filename: str, content: bytes, ctype: str = "text/plain") -> bytes:
    return _part(filename, content, ctype) + f"--{BOUNDARY}--\r\n".encode()


def _request(body: bytes, chunk_size: int) -> Request:
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/upload",
        "headers": [(b"content-type", f"multipart/form-data; boundary={BOUNDARY}".encode())],
        "query_string": b"",
    }
    chunks = [body[i : i + chunk_size] for i in range(0, len(body), chunk_size)]
    queue = list(chunks)

    async def receive():
        if not queue:
            return {"type": "http.disconnect"}
        chunk = queue.pop(0)
        return {"type": "http.request", "body": chunk, "more_body": bool(queue)}

    return Request(scope, receive)


@pytest.mark.parametrize("chunk_size", [1, 3, 7, 64, 10_000])
async def test_boundary_split_across_chunks(tmp_path: Path, chunk_size: int) -> None:
    payload = b"hello-multipart-" * 20
    request = _request(_body("a.txt", payload), chunk_size)

    stored = await save_upload(request, root=tmp_path / "files", tenant_slug="acme")

    assert stored.path.read_bytes() == payload
    assert stored.size == len(payload)
    assert stored.filename == "a.txt"
    assert list((tmp_path / "files" / "acme").glob(".upload-*")) == []


async def test_truncated_body_is_rejected(tmp_path: Path) -> None:
    body = _body("a.txt", b"abc")[:- len(f"--{BOUNDARY}--\r\n") - 4]
    request = _request(body, 8)

    with pytest.raises(UnsupportedMediaType):
        await save_upload(request, root=tmp_path / "files")

    assert list((tmp_path / "files").glob(".upload-*")) == []


async def test_too_many_parts_rejected(tmp_path: Path) -> None:
    body = _part("a.txt", b"x") + _part("b.txt", b"y") + f"--{BOUNDARY}--\r\n".encode()
    request = _request(body, 16)

    with pytest.raises(PayloadTooLarge):
        await save_upload(request, root=tmp_path / "files", max_parts=1)


async def test_part_too_large_rejected(tmp_path: Path) -> None:
    request = _request(_body("a.txt", b"x" * 100), 8)
    with pytest.raises(PayloadTooLarge):
        await save_upload(request, root=tmp_path / "files", max_bytes=10)


async def test_scanner_runs_before_rename(tmp_path: Path) -> None:
    async def reject(path: Path) -> None:
        assert path.name.startswith(".upload-"), "扫描必须发生在临时文件上"
        raise UploadRejected("infected")

    request = _request(_body("a.txt", b"mz"), 5)
    with pytest.raises(UploadRejected):
        await save_upload(request, root=tmp_path / "files", scanner=reject)

    assert list((tmp_path / "files").glob("*")) == []
