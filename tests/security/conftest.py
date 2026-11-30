from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import httpx
import jwt
import pytest
from sqlalchemy.orm import Mapped, mapped_column

from swiftapi.app.factory import build_app
from swiftapi.config.settings import Settings
from swiftapi.db import BaseModel, ShortText, TenantScopedModel, UUIDType

SECRET = "security-test-secret-please-rotate-32"


class Note(TenantScopedModel):
    __tablename__ = "sec_note"
    __module_schema__ = "sec"
    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=uuid.uuid4)
    title: Mapped[str] = mapped_column(ShortText(100))


def token(*, tenant: str | None, roles: tuple[str, ...] = ("agent",), sub: str | None = None) -> str:
    payload = {
        "sub": sub or str(uuid.uuid4()),
        "roles": list(roles),
        "iss": "swiftapi",
        "aud": "swiftapi",
        "exp": datetime.now(UTC) + timedelta(minutes=10),
    }
    if tenant:
        payload["tid"] = tenant
    return jwt.encode(payload, SECRET, algorithm="HS256")


def make_settings(tmp_path, **overrides) -> Settings:
    base = {
        "app": {"env": "test"},
        "database": {"url": f"sqlite+aiosqlite:///{tmp_path}/sec.db"},
        "tenant": {
            "enabled": True,
            "resolver": ["jwt", "header"],
            "default_slug": "acme",
            "require_resolved": True,
        },
        "security": {
            "jwt_algorithm": "HS256",
            "jwt_private_key": SECRET,
            "allow_insecure": True,
            "rate_limit": {"enabled": False},
        },
        "admin": {"enabled": False},
        "docs": {"enabled": False},
        "observability": {"log_level": "ERROR", "log_format": "json", "log_console": False},
    }
    base.update(overrides)
    return Settings(**base)


@pytest.fixture()
async def app(tmp_path):
    application = build_app(make_settings(tmp_path), include_builtin_modules=False)
    from swiftapi.core.db.unit_of_work import UnitOfWork
    from swiftapi.core.tenant.context import current_tenant, current_tenant_id

    @application.get("/api/v1/notes/{note_id}")
    async def read_note(note_id: uuid.UUID) -> dict[str, str]:
        from sqlalchemy import select

        tenant = current_tenant()
        uow = UnitOfWork(application.state.database.session_factory)
        async with uow:
            row = (await uow.session.execute(select(Note).where(Note.id == note_id))).scalar_one_or_none()
        if row is None:
            from swiftapi.core.errors.base import NotFound

            raise NotFound("不存在")
        return {"title": row.title, "tenant": tenant.slug if tenant else ""}

    @application.post("/api/v1/notes")
    async def create_note(payload: dict) -> dict[str, str]:
        uow = UnitOfWork(application.state.database.session_factory)
        async with uow:
            row = Note(title=str(payload.get("title", "")), tenant_id=current_tenant_id())
            uow.session.add(row)
            await uow.session.flush()
        return {"id": str(row.id)}

    application.state.tenant_catalog.register("acme")
    application.state.tenant_catalog.register("beta")
    async with application.state.database.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.drop_all)
        await connection.run_sync(BaseModel.metadata.create_all)
    yield application


@pytest.fixture()
async def client(app):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c
