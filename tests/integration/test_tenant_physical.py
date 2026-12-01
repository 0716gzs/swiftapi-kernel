"""物理隔离：database 级租户路由（每租户独立 SQLite 文件）。

schema 级需要 PostgreSQL（见 tests/integration/test_migrations.py 的跨方言用例
与 docs/ops/capability-matrix.md）；这里用 SQLite 文件验证路由本身。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Mapped, mapped_column

from swiftapi.app.factory import build_app
from swiftapi.config.settings import Settings
from swiftapi.core.container import RequestScope
from swiftapi.core.db.crud import CRUDBase
from swiftapi.core.db.engine import Database, create_database, create_engine_for
from swiftapi.core.db.tenant_router import TenantDatabaseRouter
from swiftapi.core.db.unit_of_work import UnitOfWork
from swiftapi.core.tenant.catalog import StaticTenantCatalog
from swiftapi.core.tenant.context import bind_tenant, reset_tenant
from swiftapi.db import BaseModel, ShortText, TenantScopedModel, UUIDType


class Ticket(TenantScopedModel):
    __tablename__ = "tenant_ticket"

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    subject: Mapped[str] = mapped_column(ShortText(64))


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    return Settings(
        app={"env": "test"},
        database={"url": f"sqlite+aiosqlite:///{tmp_path}/main.db"},
        tenant={
            "enabled": True,
            "strategy": "database",
            "database_url_template": f"sqlite+aiosqlite:///{tmp_path}/tenant_{{tenant}}.db",
        },
        docs={"enabled": False},
        observability={"log_level": "WARNING", "log_format": "console"},
    )


async def _prepare_tenant_db(settings: Settings, url: str) -> None:
    engine = create_engine_for(url, settings)
    async with engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.create_all)
    await engine.dispose()


@pytest.fixture()
async def database(settings: Settings) -> AsyncIterator[Database]:
    db = create_database(settings)
    async with db.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.create_all)
    yield db
    await db.aclose()


async def test_database_strategy_routes_to_isolated_files(
    tmp_path: Path, settings: Settings, database: Database
) -> None:
    acme_url = f"sqlite+aiosqlite:///{tmp_path}/tenant_acme.db"
    beta_url = f"sqlite+aiosqlite:///{tmp_path}/tenant_beta.db"
    await _prepare_tenant_db(settings, acme_url)
    await _prepare_tenant_db(settings, beta_url)

    router = TenantDatabaseRouter(database, settings)
    catalog = StaticTenantCatalog(
        settings.tenant.strategy,
        database_url_template=settings.tenant.database_url_template.get_secret_value(),
    )
    acme_ctx = catalog.register("acme")
    beta_ctx = catalog.register("beta")
    assert acme_ctx.database_url == acme_url
    assert beta_ctx.database_url == beta_url
    crud = CRUDBase(Ticket)

    acme_uow = UnitOfWork(await router.session_factory(acme_ctx))
    async with acme_uow:
        await crud.create(acme_uow.session, {"subject": "acme-only"}, tenant_id=acme_ctx.id)

    beta_uow = UnitOfWork(await router.session_factory(beta_ctx))
    async with beta_uow:
        rows, total = await crud.list(beta_uow.session, tenant_id=beta_ctx.id)
        assert total == 0, "beta 不能看到 acme 的数据"
        await crud.create(beta_uow.session, {"subject": "beta-only"}, tenant_id=beta_ctx.id)

    async with UnitOfWork(await router.session_factory(acme_ctx)) as uow:
        rows = list((await uow.session.execute(select(Ticket))).scalars())
        assert [row.subject for row in rows] == ["acme-only"]

    async with UnitOfWork(await router.session_factory(beta_ctx)) as uow:
        rows = list((await uow.session.execute(select(Ticket))).scalars())
        assert [row.subject for row in rows] == ["beta-only"]

    assert (tmp_path / "tenant_acme.db").exists()
    assert (tmp_path / "tenant_beta.db").exists()
    await router.aclose()


async def test_schema_strategy_on_postgresql(tmp_path: Path) -> None:
    """schema 级：每租户一个 PostgreSQL schema，DDL 与查询都落在该 schema。"""
    import os

    from sqlalchemy import text

    from swiftapi.config.settings import TenantStrategy
    from swiftapi.core.db.dialects import get_adapter
    from swiftapi.core.db.migrate.render import load_chain, write_revision
    from swiftapi.core.db.migrate.runner import MigrationRunner
    from swiftapi.core.db.migrate.schema import SchemaSnapshot, introspect

    url = os.environ.get("SWIFTAPI_TEST_DATABASE_URL", "")
    if not url.startswith("postgresql"):
        pytest.skip("schema 级需要 PostgreSQL（SWIFTAPI_TEST_DATABASE_URL）")

    schema = "tenant_acme_test"
    settings = Settings(
        app={"env": "test"},
        database={"url": url},
        tenant={"enabled": True, "strategy": TenantStrategy.SCHEMA},
        docs={"enabled": False},
        observability={"log_level": "WARNING", "log_format": "console"},
    )
    main = create_database(settings)
    adapter = get_adapter("postgresql")
    async with main.engine.begin() as connection:
        await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await connection.execute(text('DROP TABLE IF EXISTS public.tenant_ticket CASCADE'))
        await connection.execute(text(f'CREATE SCHEMA "{schema}"'))

    base = introspect(BaseModel.metadata, adapter)
    target = SchemaSnapshot(tables={"public.tenant_ticket": base.tables["public.tenant_ticket"]})
    directory = tmp_path / "migrations"
    write_revision(directory, message="tenant ticket", previous=None, target=target)

    tenant_db = create_database(
        settings, connect_args={"server_settings": {"search_path": f'"{schema}",public'}}
    )
    runner = MigrationRunner(tenant_db, adapter)
    await runner.upgrade(load_chain(directory))

    catalog = StaticTenantCatalog(TenantStrategy.SCHEMA, schema_prefix="tenant_")
    context = catalog.register("acme_test")
    assert context.schema == schema
    router = TenantDatabaseRouter(main, settings)
    crud = CRUDBase(Ticket)
    async with UnitOfWork(await router.session_factory(context)) as uow:
        await crud.create(uow.session, {"subject": "schema-only"}, tenant_id=context.id)
        rows, total = await crud.list(uow.session, tenant_id=context.id)
        assert total == 1 and rows[0].subject == "schema-only"

    async with main.engine.connect() as connection:
        exists = (
            await connection.execute(
                text(
                    "SELECT count(*) FROM information_schema.tables "
                    "WHERE table_schema = :schema AND table_name = 'tenant_ticket'"
                ),
                {"schema": schema},
            )
        ).scalar_one()
        public_exists = (
            await connection.execute(
                text(
                    "SELECT count(*) FROM information_schema.tables "
                    "WHERE table_schema = 'public' AND table_name = 'tenant_ticket'"
                )
            )
        ).scalar_one()
    assert exists == 1, "表必须建在租户 schema"
    assert public_exists == 0, "不能落到 public"

    async with main.engine.begin() as connection:
        await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
    await router.aclose()
    await tenant_db.aclose()
    await main.aclose()


async def test_container_uow_follows_tenant_context(
    tmp_path: Path, settings: Settings
) -> None:
    """请求级 `uow` provider 必须按当前租户上下文选库，而不是永远用主库。"""
    app = build_app(settings)
    catalog = app.state.tenant_catalog
    acme = catalog.register("acme")
    beta = catalog.register("beta")
    await _prepare_tenant_db(settings, acme.database_url or "")
    await _prepare_tenant_db(settings, beta.database_url or "")
    crud = CRUDBase(Ticket)

    token = bind_tenant(acme)
    try:
        scope = RequestScope()
        uow = await app.state.container.resolve("uow", scope)
        async with uow:
            await crud.create(uow.session, {"subject": "from-container"}, tenant_id=acme.id)
        await scope.close()
    finally:
        reset_tenant(token)

    async with UnitOfWork(await app.state.tenant_router.session_factory(beta)) as uow:
        _, total = await crud.list(uow.session, tenant_id=beta.id)
        assert total == 0

    await app.state.tenant_router.aclose()
    await app.state.database.aclose()
