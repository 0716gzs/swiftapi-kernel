"""应用生命周期：启动校验、失败即退出、容器冻结（架构文档 §26）。"""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import select

from swiftapi.app.factory import build_app, create_app
from swiftapi.config.settings import Settings
from swiftapi.core.http import App
from swiftapi.core.messaging.outbox import PUBLISHED, OutboxMessage, emit
from swiftapi.db import BaseModel


async def test_lifespan_seals_container(settings: Settings) -> None:
    app = build_app(settings)
    assert app.state.ready is False

    async with app.lifespan_context:  # type: ignore[union-attr]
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
    assert isinstance(app, App)
    assert app.debug is False
    # 官方 UI 关闭，契约仍然可用
    assert app.docs_url is None
    assert app.openapi_url == "/openapi.json"


async def test_lifespan_starts_outbox_relay(settings: Settings) -> None:
    relay_settings = Settings(
        app={"env": "test"},
        database={"url": settings.database.url.get_secret_value()},
        messaging={
            "enabled": True,
            "backend": "inprocess",
            "outbox_relay_enabled": True,
            "outbox_relay_interval_s": 0.05,
        },
        observability={"log_format": "console", "log_level": "INFO"},
        docs={"enabled": False},
    )
    app = build_app(relay_settings)

    async with app.state.database.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.create_all)
    async with app.state.database.session_factory() as session:
        await emit(session, "test.relay", {"value": 42})
        await session.commit()

    received: list[object] = []
    delivered = asyncio.Event()

    async def handler(envelope) -> None:  # type: ignore[no-untyped-def]
        received.append(envelope)
        delivered.set()

    app.state.bus.subscribe("test.relay", handler)

    async with app.lifespan_context:
        await asyncio.wait_for(delivered.wait(), timeout=5)

        assert len(received) == 1
        assert received[0].payload == {"value": 42}  # type: ignore[attr-defined]

        # 投递成功与状态落库是两个时刻：等中继把 published 写回
        # （必须在 lifespan 内轮询：退出 lifespan 会取消中继任务）
        status: list[str] = []
        for _ in range(50):
            async with app.state.database.session_factory() as session:
                status = list((await session.execute(select(OutboxMessage.status))).scalars())
            if status == [PUBLISHED]:
                break
            await asyncio.sleep(0.02)
        assert status == [PUBLISHED]


async def test_openapi_available(settings: Settings) -> None:
    app = build_app(settings)
    schema = app.openapi()
    assert schema["info"]["version"]
    assert "/livez" not in schema["paths"]  # 探针不污染契约
    assert "/version" in schema["paths"]
