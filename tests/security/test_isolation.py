"""租户隔离与身份边界：攻击者能不能"换一个租户看数据"。"""

from __future__ import annotations

import uuid

import httpx

from tests.security.conftest import Note, token


async def _seed(app, tenant: str, title: str) -> uuid.UUID:
    tenant_obj = app.state.tenant_catalog.get(tenant)
    assert tenant_obj is not None
    row = Note(title=title, tenant_id=tenant_obj.id)
    async with app.state.database.session_factory() as session:
        session.add(row)
        await session.commit()
    return row.id


async def test_cannot_read_other_tenant_by_id(client: httpx.AsyncClient, app) -> None:
    note_id = await _seed(app, "beta", "beta-secret")
    response = await client.get(
        f"/api/v1/notes/{note_id}", headers={"authorization": f"Bearer {token(tenant='acme')}"}
    )
    assert response.status_code == 404, response.text


async def test_header_cannot_override_jwt_tenant(client: httpx.AsyncClient, app) -> None:
    note_id = await _seed(app, "beta", "beta-secret")
    response = await client.get(
        f"/api/v1/notes/{note_id}",
        headers={
            "authorization": f"Bearer {token(tenant='acme')}",
            "x-tenant-id": "beta",
        },
    )
    assert response.status_code == 404, "JWT 的 tid 必须优先于请求头"


async def test_header_alone_must_not_grant_other_tenant(client: httpx.AsyncClient, app) -> None:
    """令牌没有 tid 时，仅凭 X-Tenant-Id 不能读到别人的数据。"""
    note_id = await _seed(app, "beta", "beta-secret")
    response = await client.get(
        f"/api/v1/notes/{note_id}",
        headers={"authorization": f"Bearer {token(tenant=None)}", "x-tenant-id": "beta"},
    )
    assert response.status_code in {400, 403, 404}, (
        f"未绑定租户的令牌 + 任意租户头读到了数据：{response.status_code} {response.text[:200]}"
    )
    assert "beta-secret" not in response.text


async def test_cannot_create_into_other_tenant(client: httpx.AsyncClient, app) -> None:
    response = await client.post(
        "/api/v1/notes",
        json={"title": "x"},
        headers={"authorization": f"Bearer {token(tenant='acme')}", "x-tenant-id": "beta"},
    )
    assert response.status_code in {200, 201}, response.text
    created_id = uuid.UUID(response.json()["id"])

    from sqlalchemy import select

    async with app.state.database.session_factory() as session:
        row = (await session.execute(select(Note).where(Note.id == created_id))).scalar_one()
        beta = app.state.tenant_catalog.get("beta")
        acme = app.state.tenant_catalog.get("acme")
        assert row.tenant_id == acme.id, (
            f"写入落到了 {row.tenant_id}（beta={beta.id}），应落在 acme={acme.id}"
        )
