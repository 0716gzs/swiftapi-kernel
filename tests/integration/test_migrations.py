"""迁移引擎：生成 → 执行 → 幂等 → 篡改检测 → 破坏性拦截。"""

from __future__ import annotations

import dataclasses
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Mapped, mapped_column
from tests.conftest import database_url

from swiftapi.config.settings import Settings
from swiftapi.core.db.dialects import get_adapter
from swiftapi.core.db.engine import Database, create_database
from swiftapi.core.db.migrate.ddl import MigrationUnsupported
from swiftapi.core.db.migrate.render import load_chain, write_revision
from swiftapi.core.db.migrate.runner import (
    MigrationChecksumMismatch,
    MigrationDestructive,
    MigrationRunner,
)
from swiftapi.core.db.migrate.schema import SchemaSnapshot, introspect, type_sql_for
from swiftapi.db import BaseModel, ShortText, UUIDType


class Account(BaseModel):
    __tablename__ = "account"
    __module_schema__ = "billing"

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    email: Mapped[str] = mapped_column(ShortText(120), unique=True)


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    return Settings(
        app={"env": "test"},
        database={"url": database_url(tmp_path, "mig")},
        observability={"log_level": "WARNING", "log_format": "console"},
        docs={"enabled": False},
    )


@pytest.fixture()
async def database(settings: Settings) -> AsyncIterator[Database]:
    db = create_database(settings)
    adapter = get_adapter(settings.database.dialect)
    async with db.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.drop_all)
        for namespace in ("billing", "platform"):
            statement = adapter.namespace_sql(namespace)
            if statement:
                await connection.exec_driver_sql(statement)
        for namespace, table in (("billing", "account"), ("platform", "schema_migrations")):
            await connection.exec_driver_sql(
                f"DROP TABLE IF EXISTS {adapter.qualify(namespace, table)}"
            )
    yield db
    await db.aclose()


def _snapshot(settings: Settings):
    """只取本测试用到的表：全量 metadata 会被其它测试模块的模型污染。"""
    full = introspect(BaseModel.metadata, get_adapter(settings.database.dialect))
    return SchemaSnapshot(tables={"billing.account": full.tables["billing.account"]})


async def _has_account(db: Database, settings: Settings) -> bool:
    """方言无关：PG 在 schema 里，MySQL/SQLite 用表前缀。"""
    from sqlalchemy import inspect

    adapter = get_adapter(settings.database.dialect)
    physical, schema_name = adapter.physical_location("billing", "account")

    def _check(connection):
        return inspect(connection).has_table(physical, schema=schema_name)

    async with db.engine.connect() as connection:
        return bool(await connection.run_sync(_check))


async def test_revision_then_upgrade_creates_table(
    tmp_path: Path, database: Database, settings: Settings
) -> None:
    directory = tmp_path / "migrations"
    write_revision(directory, message="create account", previous=None, target=_snapshot(settings))

    runner = MigrationRunner(database, get_adapter(settings.database.dialect))
    statements = await runner.upgrade(load_chain(directory))

    assert statements, "首次迁移必须产出 DDL"
    assert await _has_account(database, settings)
    assert [item.revision for item in await runner.applied()]


async def test_snapshot_generated_on_sqlite_applies_to_current_dialect(
    tmp_path: Path, database: Database, settings: Settings
) -> None:
    """同一份迁移必须跨方言：snapshot 里存 type_key，执行时按目标方言编译。"""
    sqlite_target = introspect(BaseModel.metadata, get_adapter("sqlite"))
    target = SchemaSnapshot(tables={"billing.account": sqlite_target.tables["billing.account"]})
    directory = tmp_path / "migrations"
    write_revision(directory, message="generated on sqlite", previous=None, target=target)

    runner = MigrationRunner(database, get_adapter(settings.database.dialect))
    statements = await runner.upgrade(load_chain(directory))

    assert statements, "跨方言迁移必须产出 DDL"
    assert await _has_account(database, settings)


def test_portable_type_keys_compile_to_each_dialect() -> None:
    target = introspect(BaseModel.metadata, get_adapter("sqlite"))
    columns = {column.name: column for column in target.tables["billing.account"].columns}
    assert type_sql_for(columns["id"], get_adapter("postgresql").dialect_cls()) == "UUID"
    assert (
        type_sql_for(columns["email"], get_adapter("mysql").dialect_cls())
        == "VARCHAR(120)"
    )


async def test_second_upgrade_is_noop(
    tmp_path: Path, database: Database, settings: Settings
) -> None:
    directory = tmp_path / "migrations"
    write_revision(directory, message="create account", previous=None, target=_snapshot(settings))
    runner = MigrationRunner(database, get_adapter(settings.database.dialect))
    await runner.upgrade(load_chain(directory))

    assert await runner.upgrade(load_chain(directory)) == []


async def test_add_column_via_new_revision(
    tmp_path: Path, database: Database, settings: Settings
) -> None:
    directory = tmp_path / "migrations"
    base = _snapshot(settings)
    write_revision(directory, message="v1", previous=None, target=base)
    runner = MigrationRunner(database, get_adapter(settings.database.dialect))
    await runner.upgrade(load_chain(directory))

    table = base.tables["billing.account"]
    new_column = dataclasses.replace(table.columns[1], name="nickname", nullable=True)
    extended = dataclasses.replace(table, columns=(*table.columns, new_column))
    target = dataclasses.replace(base, tables={"billing.account": extended})
    write_revision(directory, message="add nickname", previous=None, target=target)

    statements = await runner.upgrade(load_chain(directory))
    assert any("nickname" in statement.sql for statement in statements)


async def test_checksum_mismatch_detected(
    tmp_path: Path, database: Database, settings: Settings
) -> None:
    directory = tmp_path / "migrations"
    write_revision(directory, message="v1", previous=None, target=_snapshot(settings))
    runner = MigrationRunner(database, get_adapter(settings.database.dialect))
    await runner.upgrade(load_chain(directory))

    file = next(directory.glob("*.py"))
    file.write_text(file.read_text().replace("CHECKSUM = ", "CHECKSUM = 'tampered'; #'"))
    with pytest.raises(MigrationChecksumMismatch):
        await runner.upgrade(load_chain(directory))


async def test_destructive_requires_flag(
    tmp_path: Path, database: Database, settings: Settings
) -> None:
    directory = tmp_path / "migrations"
    base = _snapshot(settings)
    write_revision(directory, message="v1", previous=None, target=base)
    runner = MigrationRunner(database, get_adapter(settings.database.dialect))
    await runner.upgrade(load_chain(directory))

    table = base.tables["billing.account"]
    trimmed = dataclasses.replace(table, columns=table.columns[:1])
    target = dataclasses.replace(base, tables={"billing.account": trimmed})
    write_revision(directory, message="drop email", previous=None, target=target)

    if settings.database.dialect == "sqlite":
        # SQLite 不支持 DROP COLUMN：diff 阶段就显式失败（先于破坏性检查）
        with pytest.raises(MigrationUnsupported):
            await runner.upgrade(load_chain(directory))
        with pytest.raises(MigrationUnsupported):
            await runner.upgrade(load_chain(directory), allow_destructive=True)
    else:
        # PG/MySQL：默认拒绝，显式放行后才执行
        with pytest.raises(MigrationDestructive):
            await runner.upgrade(load_chain(directory))
        statements = await runner.upgrade(load_chain(directory), allow_destructive=True)
        assert any("DROP COLUMN" in statement.sql for statement in statements)
