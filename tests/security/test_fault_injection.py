"""故障注入：数据库不可用、缓存不可用、磁盘满、归档目录不可写。"""

from __future__ import annotations

import errno
from pathlib import Path

import httpx
import pytest

from swiftapi.app.factory import build_app
from swiftapi.config.settings import Settings
from swiftapi.core.observability.archive import LogArchiver


def _settings(tmp_path: Path, **overrides) -> Settings:
    base = {
        "app": {"env": "test"},
        "database": {"url": f"sqlite+aiosqlite:///{tmp_path}/fault.db"},
        "tenant": {"enabled": False},
        "security": {"rate_limit": {"enabled": False}},
        "docs": {"enabled": False},
        "observability": {"log_level": "ERROR", "log_format": "json", "log_console": False},
    }
    base.update(overrides)
    return Settings(**base)


async def test_database_unavailable_returns_503_without_sql(tmp_path: Path) -> None:
    settings = _settings(
        tmp_path,
        database={"url": "postgresql+asyncpg://swift:secret@127.0.0.1:1/nope"},
    )
    app = build_app(settings, include_builtin_modules=False)

    from swiftapi.core.db.unit_of_work import UnitOfWork

    @app.get("/db")
    async def read() -> dict[str, str]:
        from sqlalchemy import text

        uow = UnitOfWork(app.state.database.session_factory)
        async with uow:
            await uow.session.execute(text("select 1"))
        return {"ok": "1"}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as client:
        response = await client.get("/db")

    assert response.status_code == 503, response.text
    body = response.text
    assert response.json()["code"] == "DEPENDENCY_UNAVAILABLE"
    for leak in ("select 1", "password", "asyncpg", "postgresql://"):
        assert leak not in body, f"503 泄漏了内部细节：{leak}"


async def test_cache_unavailable_still_serves(tmp_path: Path) -> None:
    """Redis 挂了：限流降级为进程内计数，请求不能被 500。"""
    from swiftapi.core.cache.redis import RedisCache
    from swiftapi.core.http.middleware.rate_limit import RateLimitMiddleware

    settings = _settings(
        tmp_path,
        cache={"enabled": True, "backend": "redis", "url": "redis://127.0.0.1:1/0"},
        security={"rate_limit": {"enabled": True, "ip_rps": 100}},
    )
    broken = RedisCache("redis://127.0.0.1:1/0")

    statuses: list[int] = []

    async def inner(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    async def call_once() -> int:
        sent: list[dict] = []

        async def send(message):
            sent.append(message)

        async def receive():
            return {"type": "http.request", "body": b""}

        await mw(
            {"type": "http", "method": "GET", "path": "/x", "headers": [], "query_string": b""},
            receive,
            send,
        )
        return int(sent[0]["status"])

    mw = RateLimitMiddleware(inner, settings=settings, cache=broken)
    statuses.append(await call_once())
    statuses.append(await call_once())
    statuses.append(await call_once())

    assert statuses == [200, 200, 200], "缓存不可用时限流应降级而不是报错"


async def test_disk_full_upload_leaves_no_partial_file(tmp_path: Path, monkeypatch) -> None:
    from swiftapi.core.http.request import Request
    from swiftapi.core.http.uploads import save_upload

    def full_disk(*args, **kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(Path, "open", full_disk)

    sent = False

    async def receive():
        nonlocal sent
        if sent:
            return {"type": "http.disconnect"}
        sent = True
        return {"type": "http.request", "body": b"hello", "more_body": False}

    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/upload",
            "headers": [(b"content-type", b"text/plain"), (b"x-filename", b"a.txt")],
            "query_string": b"",
        },
        receive,
    )

    with pytest.raises(OSError):
        await save_upload(request, root=tmp_path / "files")

    assert list((tmp_path / "files").glob("*")) == [], "磁盘满也必须清理临时文件"


async def test_archive_with_unwritable_dir_does_not_raise(tmp_path: Path) -> None:
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "app.log").write_text("x", encoding="utf-8")

    settings = _settings(
        tmp_path,
        observability={
            "log_dir": str(logs),
            "log_archive_dir": "/proc/definitely-not-writable",
            "log_archive_enabled": True,
        },
    )
    archiver = LogArchiver(settings)
    assert archiver.archive_if_due() is None, "归档失败只能返回 None，不能抛给调用方"
    assert (logs / "app.log").exists(), "失败时不得删除原日志"
