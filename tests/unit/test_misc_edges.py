"""零散边界：包懒加载、环境判定、TS 生成分支、CRUD 辅助方法。"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.orm import Mapped, mapped_column

import swiftapi
from swiftapi.config.environments import env_label, is_local, is_production
from swiftapi.config.settings import Settings
from swiftapi.core.db.crud import CRUDBase
from swiftapi.core.docs.tsgen import generate_typescript
from swiftapi.core.errors.base import AppError
from swiftapi.db import BaseModel, ShortText, TenantScopedModel, UUIDType
from swiftapi.version import __version__ as current_version


def test_package_lazy_attributes() -> None:
    assert callable(swiftapi.create_app)
    assert callable(swiftapi.build_app)
    assert swiftapi.__version__ == current_version
    with pytest.raises(AttributeError):
        _ = swiftapi.not_a_real_attribute  # type: ignore[attr-defined]


def test_environment_helpers() -> None:
    dev = Settings(app={"env": "dev"}, docs={"enabled": False})
    prod = Settings(
        app={"env": "prod"},
        docs={"enabled": False, "require_auth": True},
        database={"allow_sqlite_in_prod": True},
    )
    assert is_local(dev) and not is_production(dev)
    assert is_production(prod) and not is_local(prod)
    assert env_label(dev) == "swiftapi@dev"


def test_tsgen_covers_collections_and_unions() -> None:
    spec = {
        "info": {"title": "t", "version": "1"},
        "paths": {"/x": {"get": {"operationId": "x.get", "responses": {}}}},
        "components": {
            "schemas": {
                "Bag": {
                    "type": "object",
                    "required": ["tags"],
                    "properties": {
                        "tags": {"type": "array", "items": {"anyOf": [{"type": "string"}, {"type": "integer"}]}},
                        "kind": {"enum": ["a", "b"]},
                        "extra": {"type": "object"},
                    },
                }
            }
        },
    }
    output = generate_typescript(spec)
    assert "tags: (string | number)[];" in output
    assert 'kind?: "a" | "b";' in output
    assert "extra?: Record<string, unknown>;" in output
    assert "response" not in output  # 没有 2xx schema 时不生成


class _Item(TenantScopedModel):
    __tablename__ = "edge_item"
    __module_schema__ = "edge"
    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(ShortText(32))


async def _session(tmp_path):
    from swiftapi.core.db.engine import create_database

    settings = Settings(
        app={"env": "test"},
        database={"url": f"sqlite+aiosqlite:///{tmp_path}/edge.db"},
        docs={"enabled": False},
    )
    database = create_database(settings)
    async with database.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.drop_all)
        await connection.run_sync(BaseModel.metadata.create_all)
    return database


async def test_crud_helpers_and_guards(tmp_path) -> None:
    database = await _session(tmp_path)
    crud = CRUDBase(_Item)
    tenant = uuid.uuid4()
    try:
        async with database.session_factory() as session:
            created = await crud.create(session, {"name": "a"}, tenant_id=tenant)
            await session.commit()
            assert await crud.exists(session, tenant_id=tenant, name="a") is True
            assert await crud.exists(session, tenant_id=tenant, name="b") is False
            assert (await crud.get_or_raise(session, created.id, tenant_id=tenant)).id == created.id

            with pytest.raises(AppError):
                await crud.create(session, {"nope": 1}, tenant_id=tenant)
            with pytest.raises(AppError):
                await crud.update(session, created, {"nope": 1})
            with pytest.raises(AppError):
                await crud.list(session, tenant_id=tenant, order_by="-nope")

            await crud.delete(session, created, soft=False)
            await session.commit()
            assert await crud.get(session, created.id, tenant_id=tenant) is None
    finally:
        await database.aclose()
