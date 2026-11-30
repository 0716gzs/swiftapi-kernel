"""认证面与信息泄漏：算法混淆、过期、错误详情、CORS 通配。"""

from __future__ import annotations

import base64
import json
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import jwt
import pytest

from swiftapi.app.factory import build_app
from swiftapi.config.settings import Settings
from swiftapi.db import BaseModel

SECRET = "auth-surface-secret-32-bytes-long!!"


def _settings(tmp_path, **security) -> Settings:
    base = {"jwt_algorithm": "HS256", "jwt_private_key": SECRET, "allow_insecure": True}
    base.update(security)
    return Settings(
        app={"env": "test"},
        database={"url": f"sqlite+aiosqlite:///{tmp_path}/auth.db"},
        security=base,
        tenant={"enabled": False},
        admin={"enabled": False},
        docs={"enabled": False},
        observability={"log_level": "ERROR", "log_format": "json", "log_console": False},
    )


@pytest.fixture()
async def client(tmp_path):
    settings = _settings(tmp_path)
    app = build_app(settings, include_builtin_modules=False)

    @app.get("/me")
    async def me(principal) -> dict[str, str]:  # type: ignore[no-untyped-def]
        return {"sub": str(principal.subject)}

    async with app.state.database.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.create_all)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c


def _b64(data: dict) -> str:
    raw = json.dumps(data, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


async def test_alg_none_is_rejected(client: httpx.AsyncClient) -> None:
    header = _b64({"alg": "none", "typ": "JWT"})
    payload = _b64(
        {
            "sub": str(uuid.uuid4()),
            "iss": "swiftapi",
            "aud": "swiftapi",
            "exp": int((datetime.now(UTC) + timedelta(minutes=5)).timestamp()),
        }
    )
    response = await client.get(
        "/me", headers={"authorization": f"Bearer {header}.{payload}."}
    )
    assert response.status_code == 401, response.text


async def test_wrong_secret_is_rejected(client: httpx.AsyncClient) -> None:
    forged = jwt.encode(
        {
            "sub": str(uuid.uuid4()),
            "iss": "swiftapi",
            "aud": "swiftapi",
            "exp": datetime.now(UTC) + timedelta(minutes=5),
        },
        "attacker-secret-attacker-secret-32",
        algorithm="HS256",
    )
    response = await client.get("/me", headers={"authorization": f"Bearer {forged}"})
    assert response.status_code == 401


async def test_expired_token_is_rejected(client: httpx.AsyncClient) -> None:
    expired = jwt.encode(
        {
            "sub": str(uuid.uuid4()),
            "iss": "swiftapi",
            "aud": "swiftapi",
            "exp": datetime.now(UTC) - timedelta(minutes=5),
        },
        SECRET,
        algorithm="HS256",
    )
    response = await client.get("/me", headers={"authorization": f"Bearer {expired}"})
    assert response.status_code == 401


async def test_wrong_audience_is_rejected(client: httpx.AsyncClient) -> None:
    token = jwt.encode(
        {
            "sub": str(uuid.uuid4()),
            "iss": "swiftapi",
            "aud": "someone-else",
            "exp": datetime.now(UTC) + timedelta(minutes=5),
        },
        SECRET,
        algorithm="HS256",
    )
    response = await client.get("/me", headers={"authorization": f"Bearer {token}"})
    assert response.status_code == 401


async def test_500_does_not_leak_internals(tmp_path) -> None:
    settings = _settings(tmp_path)
    app = build_app(settings, include_builtin_modules=False)

    @app.get("/boom")
    async def boom() -> dict[str, str]:
        raise RuntimeError("SELECT * FROM secret_table WHERE password='p@ss'")

    async with app.state.database.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.create_all)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/boom")

    assert response.status_code == 500
    body = response.text
    for leak in ("SELECT", "secret_table", "p@ss", "Traceback", 'File "'):
        assert leak not in body, f"500 泄漏了内部细节：{leak} in {body[:200]}"


async def test_cors_wildcard_with_credentials_does_not_echo_star() -> None:
    """通配 + credentials 时浏览器规范禁止返回 `*`；应回显具体 Origin。"""
    from swiftapi.core.http import App
    from swiftapi.core.http.cors import CORSMiddleware

    app = App(title="t", version="0", openapi_url="")
    app = CORSMiddleware(app, allow_origins=["*"], allow_credentials=True)  # type: ignore[assignment]

    async def receive():
        return {"type": "http.request", "body": b""}

    sent: list[dict] = []

    async def send(message):
        sent.append(message)

    async def inner(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    from swiftapi.core.http.types import ASGIApp  # noqa: F401

    mw = CORSMiddleware(inner, allow_origins=["*"], allow_credentials=True)
    await mw(
        {"type": "http", "method": "GET", "path": "/x", "headers": [(b"origin", b"https://a.example")]},
        receive,
        send,
    )
    headers = dict(sent[0]["headers"])
    assert headers.get(b"access-control-allow-origin") != b"*", (
        f"通配 + credentials 返回了 *：{headers}"
    )
