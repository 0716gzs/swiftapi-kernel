"""multipart 解析：正确性 + 三个上限（数量/单 part/总量）。"""

from __future__ import annotations

import pytest

from swiftapi.core.errors.base import PayloadTooLarge, UnsupportedMediaType
from swiftapi.core.http.multipart import is_multipart, parse_multipart

BOUNDARY = "----swiftapi-test"


def _build(*parts: tuple[str, str, str, bytes]) -> bytes:
    out = b""
    for name, filename, ctype, content in parts:
        out += f"--{BOUNDARY}\r\n".encode()
        out += (
            f'Content-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'
            f"Content-Type: {ctype}\r\n\r\n"
        ).encode()
        out += content + b"\r\n"
    out += f"--{BOUNDARY}--\r\n".encode()
    return out


CT = f"multipart/form-data; boundary={BOUNDARY}"


def test_single_file() -> None:
    body = _build(("file", "a.txt", "text/plain", b"hello"))
    parts = parse_multipart(body, CT)
    assert len(parts) == 1
    assert parts[0].filename == "a.txt"
    assert parts[0].content == b"hello"
    assert parts[0].content_type == "text/plain"


def test_multiple_files_and_fields() -> None:
    body = _build(
        ("file", "a.png", "image/png", b"\x89PNG"),
        ("file", "b.txt", "text/plain", b"x"),
    )
    parts = parse_multipart(body, CT)
    assert [p.filename for p in parts] == ["a.png", "b.txt"]


def test_binary_content_is_preserved() -> None:
    payload = bytes(range(256))
    body = _build(("file", "bin.dat", "application/octet-stream", payload))
    assert parse_multipart(body, CT)[0].content == payload


def test_boundary_quoted() -> None:
    body = _build(("file", "a.txt", "text/plain", b"x"))
    parts = parse_multipart(body, f'multipart/form-data; boundary="{BOUNDARY}"')
    assert parts[0].filename == "a.txt"


def test_missing_boundary_rejected() -> None:
    with pytest.raises(UnsupportedMediaType):
        parse_multipart(b"x", "multipart/form-data")


def test_too_many_parts_rejected() -> None:
    body = _build(*[("file", f"{i}.txt", "text/plain", b"x") for i in range(3)])
    with pytest.raises(PayloadTooLarge):
        parse_multipart(body, CT, max_parts=2)


def test_part_too_large_rejected() -> None:
    body = _build(("file", "a.txt", "text/plain", b"x" * 10))
    with pytest.raises(PayloadTooLarge):
        parse_multipart(body, CT, max_part_bytes=4)


def test_total_too_large_rejected() -> None:
    body = _build(("file", "a.txt", "text/plain", b"x" * 10))
    with pytest.raises(PayloadTooLarge):
        parse_multipart(body, CT, max_total_bytes=5)


def test_is_multipart() -> None:
    assert is_multipart(CT)
    assert not is_multipart("application/json")
