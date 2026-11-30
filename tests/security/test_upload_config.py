"""上传配置与 body limit 的一致性：启动时告警，扫描超时拒绝。"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from swiftapi.app.factory import build_app
from swiftapi.config.settings import Settings
from swiftapi.core.errors.base import UploadRejected
from swiftapi.core.http.request import Request
from swiftapi.core.http.uploads import save_upload


def _settings(tmp_path: Path, **overrides) -> Settings:
    base = {
        "app": {"env": "test"},
        "database": {"url": f"sqlite+aiosqlite:///{tmp_path}/cfg.db"},
        "tenant": {"enabled": False},
        "docs": {"enabled": False},
        "observability": {"log_level": "INFO", "log_format": "json", "log_console": True},
    }
    base.update(overrides)
    return Settings(**base)


def test_mismatch_warns_on_startup(tmp_path: Path, capsys) -> None:
    settings = _settings(
        tmp_path,
        server={"max_request_body_bytes": 1024},
        uploads={"max_bytes": 10 * 1024 * 1024},
    )
    build_app(settings, include_builtin_modules=False)
    captured = capsys.readouterr()
    assert "config.upload_exceeds_body_limit" in captured.out + captured.err


def test_aligned_config_does_not_warn(tmp_path: Path, capsys) -> None:
    settings = _settings(
        tmp_path,
        server={"max_request_body_bytes": 10 * 1024 * 1024},
        uploads={"max_bytes": 10 * 1024 * 1024},
    )
    build_app(settings, include_builtin_modules=False)
    captured = capsys.readouterr()
    assert "config.upload_exceeds_body_limit" not in captured.out + captured.err


def _request(chunks: list[bytes]) -> Request:
    queue = list(chunks)

    async def receive():
        if not queue:
            return {"type": "http.disconnect"}
        chunk = queue.pop(0)
        return {"type": "http.request", "body": chunk, "more_body": bool(queue)}

    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/upload",
            "headers": [(b"content-type", b"application/octet-stream"), (b"x-filename", b"a.bin")],
            "query_string": b"",
        },
        receive,
    )


async def test_scan_timeout_rejects(tmp_path: Path) -> None:
    async def slow(path: Path) -> None:
        await asyncio.sleep(0.5)

    with pytest.raises(UploadRejected):
        await save_upload(
            _request([b"x"]),
            root=tmp_path / "files",
            scanner=slow,
            scan_timeout_s=0.01,
        )
    assert list((tmp_path / "files").glob("*")) == []
