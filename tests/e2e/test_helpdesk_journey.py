"""端到端可行性验证：用 SwiftAPI 写一个真实小项目（helpdesk）。

这不是内核单测——它只使用公开 API 与 CLI 能做的事：
    settings 模块 → 模型 → 用例 → 路由 → 事件消费 → 迁移 → 后台 → 文档
任何一步卡住，都说明"外部用户"会卡住。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import httpx
import jwt as pyjwt
import pytest
from examples.helpdesk.app import create_app
from examples.helpdesk.models import Comment, TicketAudit
from sqlalchemy import select

from swiftapi.config.settings import Settings
from swiftapi.core.db.engine import create_database
from swiftapi.core.messaging.relay import OutboxRelay
from swiftapi.db import BaseModel

SECRET = "helpdesk-e2e-secret-key-32-bytes"


@pytest.fixture()
def settings(tmp_path) -> Settings:
    return Settings(
        app={"env": "test", "name": "helpdesk"},
        database={"url": f"sqlite+aiosqlite:///{tmp_path}/helpdesk.db"},
        tenant={"enabled": True, "resolver": ["jwt", "header"], "default_slug": "acme"},
        security={"jwt_algorithm": "HS256", "jwt_private_key": SECRET, "allow_insecure": True},
        admin={"enabled": True},
        docs={"enabled": True, "title": "Helpdesk API"},
        observability={"log_level": "WARNING", "log_format": "console"},
    )


@pytest.fixture()
async def app(settings: Settings):
    database = create_database(settings)
    async with database.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.drop_all)
        await connection.run_sync(BaseModel.metadata.create_all)
    await database.aclose()

    application = create_app(settings)
    catalog = application.state.tenant_catalog
    catalog.register("acme")
    catalog.register("beta")
    return application


@pytest.fixture()
async def client(app) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as instance:
        yield instance


def _token(role: str, tenant: str = "acme") -> str:
    payload = {
        "sub": str(uuid.uuid4()),
        "roles": [role],
        "tid": tenant,
        "iss": "swiftapi",
        "aud": "swiftapi",
        "exp": datetime.now(UTC) + timedelta(minutes=10),
    }
    return pyjwt.encode(payload, SECRET, algorithm="HS256")


def _auth(role: str, tenant: str = "acme") -> dict[str, str]:
    return {"authorization": f"Bearer {_token(role, tenant)}"}


async def test_full_ticket_journey(app, client: httpx.AsyncClient, settings: Settings) -> None:
    # 1) 客服建单
    created = await client.post(
        "/api/v1/tickets",
        json={"subject": "登录失败", "body": "输入正确密码仍提示错误", "priority": 3},
        headers=_auth("agent"),
    )
    assert created.status_code == 201, created.text
    ticket = created.json()
    assert ticket["status"] == "open"

    # 2) 列表与详情
    listing = await client.get("/api/v1/tickets", headers=_auth("agent"))
    assert listing.status_code == 200
    assert listing.json()["total"] == 1

    detail = await client.get(f"/api/v1/tickets/{ticket['id']}", headers=_auth("agent"))
    assert detail.status_code == 200

    # 3) 客户追加评论
    comment = await client.post(
        f"/api/v1/tickets/{ticket['id']}/comments",
        json={"body": "补充：公司网络环境"},
        headers=_auth("customer"),
    )
    assert comment.status_code == 201, comment.text

    comments = await client.get(
        f"/api/v1/tickets/{ticket['id']}/comments", headers=_auth("agent")
    )
    assert comments.json()["total"] == 1

    # 4) 客户不能关单（权限边界）
    denied = await client.post(f"/api/v1/tickets/{ticket['id']}/close", headers=_auth("customer"))
    assert denied.status_code == 403
    assert denied.json()["code"] == "PERMISSION_DENIED"

    # 5) 客服关单
    closed = await client.post(f"/api/v1/tickets/{ticket['id']}/close", headers=_auth("agent"))
    assert closed.status_code == 200
    assert closed.json()["status"] == "closed"

    # 6) Outbox 中继把事件投给消费者 → 落审计表
    relay = OutboxRelay(app.state.database.session_factory, app.state.bus)
    result = await relay.run_once(now=datetime.now(UTC) + timedelta(seconds=5))
    assert result.published >= 3, f"应投递 建单/评论/关单 三条事件，实际 {result}"

    database = create_database(settings)
    try:
        async with database.session_factory() as session:
            audits = list((await session.execute(select(TicketAudit))).scalars())
            comments_in_db = list((await session.execute(select(Comment))).scalars())
    finally:
        await database.aclose()

    assert len(comments_in_db) == 1
    assert {audit.event_type for audit in audits} == {
        "helpdesk.ticket.created",
        "helpdesk.comment.added",
        "helpdesk.ticket.closed",
    }

    # 7) 后台能看到工单
    admin = await client.get("/admin/tickets", headers=_auth("admin"))
    assert admin.status_code == 200
    assert "登录失败" in admin.text

    # 8) 文档页包含工单接口
    docs = await client.get("/docs")
    assert docs.status_code == 200
    assert "tickets.create_ticket" in docs.text


async def test_cross_tenant_isolation(client: httpx.AsyncClient) -> None:
    created = await client.post(
        "/api/v1/tickets",
        json={"subject": "租户隔离", "body": "A 租户的单", "priority": 1},
        headers=_auth("agent", "acme"),
    )
    ticket_id = created.json()["id"]

    other = await client.get(f"/api/v1/tickets/{ticket_id}", headers=_auth("agent", "beta"))
    assert other.status_code == 404

    listing = await client.get("/api/v1/tickets", headers=_auth("agent", "beta"))
    assert listing.json()["total"] == 0
