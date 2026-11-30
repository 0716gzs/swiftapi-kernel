"""上传与出站：目录穿越、类型/大小、SSRF（内网/元数据/协议/重定向）。"""

from __future__ import annotations

import socket
from pathlib import Path

import httpx
import pytest

from swiftapi.app.factory import build_app
from swiftapi.config.settings import Settings
from swiftapi.core.http.request import Request
from swiftapi.core.http.uploads import safe_filename, save_upload
from swiftapi.core.resilience.client import BlockedDestination, OutboundClient
from swiftapi.db import BaseModel


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        app={"env": "test"},
        database={"url": f"sqlite+aiosqlite:///{tmp_path}/up.db"},
        tenant={"enabled": False},
        docs={"enabled": False},
        observability={"log_level": "ERROR", "log_format": "json", "log_console": False},
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("../../etc/passwd", "passwd"),
        ("..\\..\\windows\\win.ini", "win.ini"),
        ("a/b/c.txt", "c.txt"),
        ("...", "upload.bin"),
        ("..", "upload.bin"),
        ("con", "upload.bin"),
        ("x\x00.txt", "x.txt"),
        ("名字.txt", "txt"),
    ],
)
def test_safe_filename(raw: str, expected: str) -> None:
    assert safe_filename(raw) == expected


def test_safe_filename_length_capped() -> None:
    assert len(safe_filename("a" * 500)) == 100


async def test_upload_cannot_escape_root(tmp_path: Path) -> None:
    app = build_app(_settings(tmp_path), include_builtin_modules=False)
    root = tmp_path / "files"

    @app.post("/upload")
    async def upload(request: Request) -> dict[str, str]:
        stored = await save_upload(request, root=root, tenant_slug="acme")
        return {"path": str(stored.path), "name": stored.filename}

    async with app.state.database.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.create_all)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as client:
        response = await client.post(
            "/upload",
            content=b"pwned",
            headers={"x-filename": "../../../../tmp/escape.txt", "content-type": "text/plain"},
        )
    assert response.status_code == 200, response.text
    assert (root / "acme").resolve() in Path(response.json()["path"]).parents
    assert not (tmp_path / "escape.txt").exists()


async def test_upload_rejects_bad_type_and_oversize(tmp_path: Path) -> None:
    app = build_app(_settings(tmp_path), include_builtin_modules=False)

    @app.post("/upload")
    async def upload(request: Request) -> dict[str, str]:
        stored = await save_upload(
            request,
            root=tmp_path / "files",
            max_bytes=4,
            allowed_types=frozenset({"image/png"}),
        )
        return {"size": str(stored.size)}

    async with app.state.database.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.create_all)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as client:
        too_big = await client.post(
            "/upload", content=b"0123456789", headers={"content-type": "image/png"}
        )
        bad_type = await client.post(
            "/upload", content=b"x", headers={"content-type": "text/html"}
        )
    assert too_big.status_code == 413
    assert bad_type.status_code == 415


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "gopher://127.0.0.1:6379/_PING",
        "ftp://example.com/x",
        "http://user:pass@example.com/",
        "http://localhost/livez",
        "http://127.0.0.1/livez",
        "http://127.0.0.1:8099/livez",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/livez",
        "http://10.1.2.3/",
        "http://192.168.0.1/",
        "http://0.0.0.0/",
    ],
)
async def test_ssrf_blocks_dangerous_targets(url: str) -> None:
    client = OutboundClient(transport=httpx.MockTransport(lambda request: httpx.Response(200)))
    with pytest.raises(BlockedDestination):
        await client.request("GET", url)
    await client.aclose()


async def test_ssrf_blocks_private_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_getaddrinfo(host, port, **kwargs):  # type: ignore[no-untyped-def]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", port))]

    monkeypatch.setattr("asyncio.get_running_loop", lambda: _Loop(fake_getaddrinfo))
    client = OutboundClient(check_dns=True)
    with pytest.raises(BlockedDestination):
        await client.request("GET", "http://rebind.example.com/")
    await client.aclose()


async def test_allow_private_is_explicit_opt_in() -> None:
    client = OutboundClient(
        allow_private=True,
        transport=httpx.MockTransport(lambda request: httpx.Response(200)),
    )
    response = await client.request("GET", "http://127.0.0.1:8099/livez")
    assert response.status_code == 200
    await client.aclose()


async def test_allowed_hosts_is_enforced() -> None:
    client = OutboundClient(
        allowed_hosts=("api.stripe.com",),
        transport=httpx.MockTransport(lambda request: httpx.Response(200)),
    )
    with pytest.raises(BlockedDestination):
        await client.request("GET", "http://evil.example.com/")
    await client.aclose()


class _Loop:
    def __init__(self, resolver) -> None:
        self._resolver = resolver

    async def getaddrinfo(self, host, port, **kwargs):  # type: ignore[no-untyped-def]
        return self._resolver(host, port, **kwargs)
