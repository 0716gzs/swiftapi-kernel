"""save_upload 直接吃 multipart：安全落盘 + 类型/大小校验。"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from swiftapi.app.factory import build_app
from swiftapi.config.settings import Settings
from swiftapi.core.http.request import Request
from swiftapi.core.http.uploads import save_upload
from swiftapi.db import BaseModel

BOUNDARY = "----swiftapi-upload"


def _multipart(filename: str, content: bytes, ctype: str = "text/plain") -> tuple[bytes, str]:
    body = (
        f"--{BOUNDARY}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        f"Content-Type: {ctype}\r\n\r\n"
    ).encode() + content + f"\r\n--{BOUNDARY}--\r\n".encode()
    return body, f"multipart/form-data; boundary={BOUNDARY}"


@pytest.fixture()
async def app(tmp_path: Path):
    settings = Settings(
        app={"env": "test"},
        database={"url": f"sqlite+aiosqlite:///{tmp_path}/mp.db"},
        tenant={"enabled": False},
        docs={"enabled": False},
        observability={"log_level": "ERROR", "log_format": "json", "log_console": False},
    )
    application = build_app(settings, include_builtin_modules=False)

    @application.post("/upload")
    async def upload(request: Request) -> dict[str, str]:
        stored = await save_upload(request, root=tmp_path / "files", max_bytes=1024)
        return {"path": str(stored.path), "name": stored.filename, "type": stored.content_type}

    async with application.state.database.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.create_all)
    return application


async def test_multipart_upload_stores_safely(app, tmp_path: Path) -> None:
    body, content_type = _multipart("../../etc/passwd", b"hello", "text/plain")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as client:
        response = await client.post("/upload", content=body, headers={"content-type": content_type})

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["name"] == "passwd"
    assert (tmp_path / "files").resolve() in Path(payload["path"]).parents


async def test_multipart_rejects_disallowed_type(app, tmp_path: Path) -> None:
    settings = Settings(
        app={"env": "test"},
        database={"url": f"sqlite+aiosqlite:///{tmp_path}/mp2.db"},
        tenant={"enabled": False},
        docs={"enabled": False},
        observability={"log_level": "ERROR", "log_format": "json", "log_console": False},
    )
    application = build_app(settings, include_builtin_modules=False)

    @application.post("/upload")
    async def upload(request: Request) -> dict[str, str]:
        await save_upload(
            request,
            root=tmp_path / "files",
            allowed_types=frozenset({"image/png"}),
        )
        return {"ok": "1"}

    async with application.state.database.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.create_all)

    body, content_type = _multipart("x.html", b"<script>alert(1)</script>", "text/html")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=application), base_url="http://t"
    ) as client:
        response = await client.post("/upload", content=body, headers={"content-type": content_type})
    assert response.status_code == 415
