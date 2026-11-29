"""限流：窗口计数、429 + Retry-After、关闭时不限流。"""

from __future__ import annotations

import httpx
import pytest

from swiftapi.app.factory import build_app
from swiftapi.config.settings import Settings


def _settings(tmp_path, *, enabled: bool, ip_rps: int = 2) -> Settings:
    return Settings(
        app={"env": "test"},
        database={"url": f"sqlite+aiosqlite:///{tmp_path}/rl.db"},
        cache={"enabled": True, "backend": "memory"},
        security={
            "rate_limit": {"enabled": enabled, "backend": "auto", "ip_rps": ip_rps}
        },
        tenant={"enabled": False},
        docs={"enabled": False},
        observability={"log_level": "WARNING", "log_format": "console"},
    )


@pytest.fixture()
def app(tmp_path):
    return build_app(_settings(tmp_path, enabled=True, ip_rps=2))


@pytest.fixture()
async def client(app) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as instance:
        yield instance


async def test_exceeding_quota_returns_429(client: httpx.AsyncClient) -> None:
    first = await client.get("/version")
    second = await client.get("/version")
    third = await client.get("/version")

    assert first.status_code == 200
    assert second.status_code == 200
    assert third.status_code == 429
    assert third.headers["retry-after"] == "1"
    assert third.json()["code"] == "RATE_LIMITED"


async def test_disabled_allows_all(tmp_path) -> None:
    app = build_app(_settings(tmp_path, enabled=False, ip_rps=1))
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        responses = [await client.get("/version") for _ in range(5)]
    assert all(response.status_code == 200 for response in responses)
