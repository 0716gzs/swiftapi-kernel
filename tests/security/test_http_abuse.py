"""HTTP 层滥用：限流绕过、CSRF 伪造、CSV 注入、畸形输入、并发幂等。"""

from __future__ import annotations

import hashlib
import hmac
import re
import uuid
from datetime import UTC, datetime

import httpx
import jwt
import pytest
from sqlalchemy import select

from swiftapi.app.factory import build_app
from swiftapi.config.settings import Settings
from swiftapi.core.db.engine import create_database
from swiftapi.core.db.unit_of_work import UnitOfWork
from swiftapi.core.http.request import Request
from swiftapi.db import BaseModel
from swiftapi.modules.users.model.user import User

SECRET = "abuse-test-secret-key-32-bytes-long"


def _token(sub: str, roles: tuple[str, ...] = ("admin",)) -> str:
    return jwt.encode(
        {
            "sub": sub,
            "roles": list(roles),
            "iss": "swiftapi",
            "aud": "swiftapi",
            "exp": datetime.now(UTC).replace(year=datetime.now(UTC).year + 1),
        },
        SECRET,
        algorithm="HS256",
    )


@pytest.fixture()
def settings(tmp_path) -> Settings:
    return Settings(
        app={"env": "test", "name": "swiftapi", "timezone": "UTC"},
        database={"url": f"sqlite+aiosqlite:///{tmp_path}/abuse.db"},
        security={
            "jwt_algorithm": "HS256",
            "jwt_private_key": SECRET,
            "allow_insecure": True,
            "rate_limit": {"enabled": True, "ip_rps": 3, "tenant_rps": 3, "user_rps": 3},
        },
        tenant={"enabled": False},
        admin={"enabled": True, "ip_allowlist": []},
        docs={"enabled": False},
        observability={"log_level": "ERROR", "log_format": "json", "log_console": False},
    )


@pytest.fixture()
async def app(settings: Settings):
    database = create_database(settings)
    async with database.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.drop_all)
        await connection.run_sync(BaseModel.metadata.create_all)
        await connection.execute(
            User.__table__.insert().values(
                id=uuid.uuid4(),
                tenant_id=uuid.UUID("00000000-0000-0000-0000-000000000000"),
                email="victim@example.com",
                display_name="=cmd|'/c calc'!A1",
                status="active",
                password_hash="x",
                version=1,
                created_at=datetime.now(UTC),
                updated_at=datetime.now(UTC),
            )
        )
    await database.aclose()
    return build_app(settings)


@pytest.fixture()
async def client(app):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c


async def test_rate_limit_not_bypassable_by_tenant_header(client: httpx.AsyncClient) -> None:
    statuses = []
    for index in range(10):
        response = await client.get("/livez", headers={"x-tenant-id": f"t-{index}"})
        statuses.append(response.status_code)
    assert 429 in statuses, f"换租户头绕过了限流：{statuses}"


async def test_csrf_token_cannot_be_forged_from_public_config(
    client: httpx.AsyncClient, app
) -> None:
    """app.name/env/timezone 是公开信息；用它们派生的 CSRF 必须无效。"""
    subject = str(uuid.uuid4())
    day = datetime.now(UTC).strftime("%Y%m%d")
    material = "swiftapi:test:UTC"
    forged = hmac.new(
        hashlib.sha256(material.encode()).digest(),
        f"{subject}:{day}".encode(),
        hashlib.sha256,
    ).hexdigest()[:32]

    headers = {"authorization": f"Bearer {_token(subject)}"}
    page = await client.get("/admin/users", headers=headers)
    target = re.search(r"name='ids' value='([0-9a-f-]+)'", page.text)
    assert target, page.text[:300]

    response = await client.post(
        f"/admin/users/{target.group(1)}",
        data={"csrf": forged, "display_name": "pwned"},
        headers=headers,
    )
    assert response.status_code == 403, f"伪造的 CSRF 被接受：{response.status_code}"


async def test_csv_export_neutralizes_formulas(client: httpx.AsyncClient) -> None:
    import csv
    import io

    headers = {"authorization": f"Bearer {_token(str(uuid.uuid4()))}"}
    response = await client.get("/admin/users/export.csv", headers=headers)
    assert response.status_code == 200
    rows = list(csv.reader(io.StringIO(response.text)))
    header, first = rows[0], rows[1]
    cell = first[header.index("display_name")]
    assert cell.startswith("'="), f"CSV 公式注入未处理：{cell!r}"


async def test_admin_detail_with_malformed_id_is_404_not_500(client: httpx.AsyncClient) -> None:
    headers = {"authorization": f"Bearer {_token(str(uuid.uuid4()))}"}
    response = await client.get("/admin/users/not-a-uuid", headers=headers)
    assert response.status_code == 404, f"畸形 ID 触发 {response.status_code}：{response.text[:200]}"


from pydantic import BaseModel as PydanticModel  # noqa: E402
from sqlalchemy.orm import Mapped, mapped_column  # noqa: E402


class Body(PydanticModel):
    name: str


class IdemRow(BaseModel):
    __tablename__ = "idem_row"
    __module_schema__ = "sec"
    id: Mapped[uuid.UUID] = mapped_column(
        __import__("swiftapi.core.db.types", fromlist=["UUIDType"]).UUIDType,
        primary_key=True,
        default=uuid.uuid4,
    )
    name: Mapped[str] = mapped_column(
        __import__("swiftapi.db", fromlist=["ShortText"]).ShortText(32)
    )


async def test_idempotent_create_under_concurrency(tmp_path) -> None:
    """并发的同 key 请求：不能 5xx，也不能写两条。"""
    from swiftapi.core.http.idempotency import (
        HEADER,
        hash_payload,
        load_replay,
        remember,
        replay_response,
    )
    cfg = Settings(
        app={"env": "test"},
        database={"url": f"sqlite+aiosqlite:///{tmp_path}/idem.db"},
        tenant={"enabled": False},
        docs={"enabled": False},
        observability={"log_level": "ERROR", "log_format": "json", "log_console": False},
    )
    app = build_app(cfg, include_builtin_modules=False)
    async with app.state.database.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.create_all)

    @app.post("/rows")
    async def create(payload: Body, request: Request) -> object:
        key = request.headers.get(HEADER)
        uow = UnitOfWork(app.state.database.session_factory)
        async with uow:
            if key:
                replay = await load_replay(
                    uow.session,
                    tenant_id=uuid.UUID(int=0),
                    key=key,
                    endpoint="POST /rows",
                    request_hash=hash_payload(payload),
                )
                if replay is not None:
                    return replay_response(replay)
            row = IdemRow(name=payload.name)
            uow.session.add(row)
            await uow.session.flush()
            if key:
                await remember(
                    uow.session,
                    tenant_id=uuid.UUID(int=0),
                    key=key,
                    endpoint="POST /rows",
                    request_hash=hash_payload(payload),
                    status_code=201,
                    body={"id": str(row.id)},
                )
        return {"id": str(row.id)}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as client:
        responses = await __import__("asyncio").gather(
            *[client.post("/rows", json={"name": "x"}, headers={"idempotency-key": "k-1"}) for _ in range(3)]
        )
    codes = sorted(response.status_code for response in responses)

    async with app.state.database.session_factory() as session:
        rows = list((await session.execute(select(IdemRow))).scalars())

    assert all(code < 500 for code in codes), f"并发幂等返回了 5xx：{codes}"
    assert len(rows) == 1, f"同一 key 写了 {len(rows)} 条（HTTP {codes}）"
