"""管理后台的租户边界：列表与导出都不能跨租户。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import httpx
import jwt
import pytest
from pydantic import BaseModel as PydanticModel

from swiftapi.app.factory import build_app
from swiftapi.config.settings import Settings
from swiftapi.core.admin.registry import AdminModel, AdminRegistry
from swiftapi.core.admin.views import build_admin_router
from swiftapi.db import BaseModel
from tests.security.conftest import Note

SECRET = "admin-scope-secret-32-bytes-long!!"


class NoteForm(PydanticModel):
    title: str


def _token(sub: str, tenant: str) -> str:
    return jwt.encode(
        {
            "sub": sub,
            "roles": ["admin"],
            "tid": tenant,
            "iss": "swiftapi",
            "aud": "swiftapi",
            "exp": datetime.now(UTC) + timedelta(minutes=10),
        },
        SECRET,
        algorithm="HS256",
    )


@pytest.fixture()
async def scoped_app(tmp_path):
    settings = Settings(
        app={"env": "test"},
        database={"url": f"sqlite+aiosqlite:///{tmp_path}/scope.db"},
        tenant={"enabled": True, "resolver": ["jwt"], "default_slug": "acme"},
        security={"jwt_algorithm": "HS256", "jwt_private_key": SECRET, "allow_insecure": True},
        admin={"enabled": True, "ip_allowlist": []},
        docs={"enabled": False},
        observability={"log_level": "ERROR", "log_format": "json", "log_console": False},
    )
    app = build_app(settings, include_builtin_modules=False)
    registry = AdminRegistry()
    registry.register(
        AdminModel(slug="notes", model=Note, form_schema=NoteForm, list_fields=("id", "title"))
    )
    app.include_router(build_admin_router(settings, registry))
    app.state.tenant_catalog.register("acme")
    app.state.tenant_catalog.register("beta")

    async with app.state.database.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.create_all)

    for slug, title in (("acme", "acme-note"), ("beta", "beta-secret")):
        tenant = app.state.tenant_catalog.get(slug)
        assert tenant is not None
        async with app.state.database.session_factory() as session:
            session.add(Note(title=title, tenant_id=tenant.id))
            await session.commit()
    yield app


async def test_admin_list_is_tenant_scoped(scoped_app) -> None:
    headers = {"authorization": f"Bearer {_token(str(uuid.uuid4()), 'acme')}"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=scoped_app), base_url="http://t"
    ) as client:
        response = await client.get("/admin/notes", headers=headers)
    assert response.status_code == 200
    assert "beta-secret" not in response.text, "后台列表跨租户泄漏"


async def test_admin_export_is_tenant_scoped(scoped_app) -> None:
    headers = {"authorization": f"Bearer {_token(str(uuid.uuid4()), 'acme')}"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=scoped_app), base_url="http://t"
    ) as client:
        response = await client.get("/admin/notes/export.csv", headers=headers)
    assert response.status_code == 200
    assert "beta-secret" not in response.text, "CSV 导出跨租户泄漏"
