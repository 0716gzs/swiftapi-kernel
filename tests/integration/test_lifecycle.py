"""应用生命周期：启动校验、失败即退出、容器冻结（架构文档 §26）。"""

from __future__ import annotations

import pytest
from fastapi import FastAPI

from swiftapi.app.factory import build_app, create_app
from swiftapi.config.settings import Settings


async def test_lifespan_seals_container(settings: Settings) -> None:
    app = build_app(settings)
    assert app.state.ready is False

    async with app.router.lifespan_context(app):  # type: ignore[attr-defined]
        assert app.state.ready is True
        assert "settings" in app.state.container

    assert app.state.ready is False


def test_create_app_exits_on_invalid_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SWIFTAPI__SERVER__WORKERS", "4")  # SQLite 只允许 1 个 worker
    with pytest.raises(SystemExit) as exc:
        create_app()
    assert exc.value.code == 1


def test_build_app_never_debug(settings: Settings) -> None:
    app = build_app(settings)
    assert isinstance(app, FastAPI)
    assert app.debug is False
    # 官方 UI 关闭，契约仍然可用
    assert app.docs_url is None
    assert app.openapi_url == "/openapi.json"


async def test_openapi_available(settings: Settings) -> None:
    app = build_app(settings)
    schema = app.openapi()
    assert schema["info"]["version"]
    assert "/livez" not in schema["paths"]  # 探针不污染契约
    assert "/version" in schema["paths"]
