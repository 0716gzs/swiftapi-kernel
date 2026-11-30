"""请求体采样日志：采样开关 + 脱敏（不能把密码写进日志）。"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from pydantic import BaseModel

from swiftapi.app.factory import build_app
from swiftapi.config.settings import Settings
from swiftapi.core.errors.handlers import register_exception_handlers
from swiftapi.core.http import App


@pytest.fixture()
def _restore_logging() -> Iterator[None]:
    root = logging.getLogger()
    saved = list(root.handlers)
    saved_level = root.level
    yield
    for handler in list(root.handlers):
        handler.close()
        root.removeHandler(handler)
    for handler in saved:
        root.addHandler(handler)
    root.setLevel(saved_level)


def _settings(tmp_path: Path, *, ratio: float) -> Settings:
    return Settings(
        app={"env": "test"},
        database={"url": f"sqlite+aiosqlite:///{tmp_path}/body.db"},
        observability={
            "log_level": "INFO",
            "log_format": "json",
            "log_to_file": True,
            "log_dir": str(tmp_path / "logs"),
            "log_console": False,
            "log_request_body": True,
            "log_request_body_sample_ratio": ratio,
        },
        docs={"enabled": False},
    )


class Payload(BaseModel):
    email: str | None = None
    password: str | None = None
    note: str | None = None
    blob: str | None = None


def _app(tmp_path: Path, *, ratio: float) -> App:
    settings = _settings(tmp_path, ratio=ratio)
    app = build_app(settings, include_builtin_modules=False)
    register_exception_handlers(app)

    @app.post("/echo")
    async def echo(payload: Payload) -> dict:
        return {"ok": True}

    return app


async def _post(app: App) -> None:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as client:
        response = await client.post(
            "/echo",
            json={"email": "a@b.com", "password": "s3cret", "note": "电话 13812345678"},
        )
        assert response.status_code == 200


def _flush() -> None:
    for handler in logging.getLogger().handlers:
        handler.flush()


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.exists() else ""


async def test_body_is_logged_and_masked(tmp_path: Path, _restore_logging: None) -> None:
    app = _app(tmp_path, ratio=1.0)
    await _post(app)
    _flush()

    text = _read(tmp_path / "logs" / "app.log")
    assert "http.body" in text
    assert "a@b.com" not in text, "邮箱必须脱敏"
    assert "s3cret" not in text, "密码必须脱敏"
    assert "13812345678" not in text, "手机号必须脱敏"
    assert '"email":"***"' in text or '"email": "***"' in text


async def test_ratio_zero_logs_nothing(tmp_path: Path, _restore_logging: None) -> None:
    app = _app(tmp_path, ratio=0.0)
    await _post(app)
    _flush()

    text = _read(tmp_path / "logs" / "app.log")
    assert "http.body" not in text


async def test_oversized_body_is_truncated(tmp_path: Path, _restore_logging: None) -> None:
    settings = _settings(tmp_path, ratio=1.0)
    settings = settings.model_copy(
        update={"observability": settings.observability.model_copy(update={"log_request_body_max_chars": 50})}
    )
    app = build_app(settings, include_builtin_modules=False)

    @app.post("/big")
    async def big(payload: Payload) -> dict[str, bool]:
        return {"ok": True}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as client:
        await client.post("/big", json={"blob": "x" * 5000})
    _flush()

    text = _read(tmp_path / "logs" / "app.log")
    assert "truncated" in text


async def test_minute_budget_caps_logging(tmp_path: Path, _restore_logging: None) -> None:
    """预算上限：每分钟最多 N 条，超出后不再写（防止高 QPS 打满磁盘）。"""
    settings = _settings(tmp_path, ratio=1.0).model_copy(
        update={
            "observability": _settings(tmp_path, ratio=1.0).observability.model_copy(
                update={"log_request_body_max_per_minute": 1}
            )
        }
    )
    app = build_app(settings, include_builtin_modules=False)

    @app.post("/echo")
    async def echo(payload: Payload) -> dict[str, bool]:
        return {"ok": True}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as client:
        for _ in range(3):
            assert (
                await client.post("/echo", json={"password": "x"})
            ).status_code == 200
    _flush()

    text = _read(tmp_path / "logs" / "app.log")
    assert text.count('"http.body"') == 1
    assert "budget_exceeded" in text


async def test_budget_is_divided_by_replicas(tmp_path: Path, _restore_logging: None) -> None:
    """集群预算 3/分钟 + 3 副本 → 单副本只允许 1 条/分钟。"""
    base = _settings(tmp_path, ratio=1.0)
    settings = base.model_copy(
        update={
            "observability": base.observability.model_copy(
                update={
                    "log_request_body_max_per_minute": 3,
                    "log_request_body_replicas": 3,
                }
            )
        }
    )
    app = build_app(settings, include_builtin_modules=False)

    @app.post("/echo")
    async def echo(payload: Payload) -> dict[str, bool]:
        return {"ok": True}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as client:
        for _ in range(3):
            assert (await client.post("/echo", json={"password": "x"})).status_code == 200
    _flush()

    text = _read(tmp_path / "logs" / "app.log")
    assert text.count('"http.body"') == 1, "单副本预算 = 3/3 = 1 条/分钟"
    assert '"replicas":3' in text or '"replicas": 3' in text
