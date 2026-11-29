"""测试夹具：应用、客户端、配置。

注意：测试专用代码只存在于 tests/ 下，src/ 内没有任何测试钩子。
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest

from swiftapi.app.factory import build_app
from swiftapi.config.settings import Settings


@pytest.fixture()
def settings(tmp_path) -> Settings:
    return Settings(
        app={"env": "test"},
        database={"url": f"sqlite+aiosqlite:///{tmp_path}/app.db"},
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
