"""测试夹具：应用、客户端、配置。

注意：测试专用代码只存在于 tests/ 下，src/ 内没有任何测试钩子。
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator

import httpx
import pytest

from swiftapi.app.factory import build_app
from swiftapi.config.settings import Settings


def database_url(tmp_path, name: str = "app") -> str:
    """优先使用真实数据库（CI 矩阵），否则落到临时 SQLite。"""
    return os.environ.get("SWIFTAPI_TEST_DATABASE_URL") or f"sqlite+aiosqlite:///{tmp_path}/{name}.db"


@pytest.fixture()
def settings(tmp_path) -> Settings:
    return Settings(
        app={"env": "test"},
        database={"url": database_url(tmp_path)},
        observability={"log_format": "console", "log_level": "WARNING"},
        docs={"enabled": False},
    )


@pytest.fixture()
def app(settings: Settings):
    return build_app(settings)


@pytest.fixture()
async def client(app) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as instance:
        yield instance
