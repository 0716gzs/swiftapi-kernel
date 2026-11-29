"""迁移引擎：生成 → 执行 → 幂等 → 篡改检测 → 破坏性拦截。"""

from __future__ import annotations

import dataclasses
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Mapped, mapped_column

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
from swiftapi.core.db.migrate.schema import SchemaSnapshot, introspect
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
        database={"url": f"sqlite+aiosqlite:///{tmp_path}/mig.db"},
        observability={"log_level": "WARNING", "log_format": "console"},
        docs={"enabled": False},
    )


@pytest.fixture()
async def database(settings: Settings) -> AsyncIterator[Database]:
    db = create_database(settings)
    yield db
    await db.aclose()


def _snapshot():
    """只取本测试用到的表：全量 metadata 会被其它测试模块的模型污染。"""
    full = introspect(BaseModel.metadata, get_adapter("sqlite"))
    return SchemaSnapshot(tables={"billing.account": full.tables["billing.account"]})


async def _tables(db: Database) -> set[str]:
    async with db.engine.connect() as connection:
        result = await connection.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
        return {row[0] for row in result.fetchall()}


async def test_revision_then_upgrade_creates_table(
    tmp_path: Path, database: Database
) -> None:
    directory = tmp_path / "migrations"
    write_revision(directory, message="create account", previous=None, target=_snapshot())

    runner = MigrationRunner(database, get_adapter("sqlite"))
    statements = await runner.upgrade(load_chain(directory))

    assert statements, "首次迁移必须产出 DDL"
    assert "billing__account" in await _tables(database)
    assert [item.revision for item in await runner.applied()]


async def test_second_upgrade_is_noop(tmp_path: Path, database: Database) -> None:
    directory = tmp_path / "migrations"
    write_revision(directory, message="create account", previous=None, target=_snapshot())
    runner = MigrationRunner(database, get_adapter("sqlite"))
    await runner.upgrade(load_chain(directory))

    assert await runner.upgrade(load_chain(directory)) == []


async def test_add_column_via_new_revision(tmp_path: Path, database: Database) -> None:
    directory = tmp_path / "migrations"
    base = _snapshot()
    write_revision(directory, message="v1", previous=None, target=base)
    runner = MigrationRunner(database, get_adapter("sqlite"))
    await runner.upgrade(load_chain(directory))

    table = base.tables["billing.account"]
    new_column = dataclasses.replace(table.columns[1], name="nickname", nullable=True)
    extended = dataclasses.replace(table, columns=(*table.columns, new_column))
    target = dataclasses.replace(base, tables={"billing.account": extended})
    write_revision(directory, message="add nickname", previous=None, target=target)

    statements = await runner.upgrade(load_chain(directory))
    assert any("nickname" in statement.sql for statement in statements)


async def test_checksum_mismatch_detected(tmp_path: Path, database: Database) -> None:
    directory = tmp_path / "migrations"
    write_revision(directory, message="v1", previous=None, target=_snapshot())
    runner = MigrationRunner(database, get_adapter("sqlite"))
    await runner.upgrade(load_chain(directory))

    file = next(directory.glob("*.py"))
    file.write_text(file.read_text().replace("CHECKSUM = ", "CHECKSUM = 'tampered'; #'"))
    with pytest.raises(MigrationChecksumMismatch):
        await runner.upgrade(load_chain(directory))


async def test_destructive_requires_flag(tmp_path: Path, database: Database) -> None:
    directory = tmp_path / "migrations"
    base = _snapshot()
    write_revision(directory, message="v1", previous=None, target=base)
    runner = MigrationRunner(database, get_adapter("sqlite"))
    await runner.upgrade(load_chain(directory))

    table = base.tables["billing.account"]
    trimmed = dataclasses.replace(table, columns=table.columns[:1])
    target = dataclasses.replace(base, tables={"billing.account": trimmed})
    write_revision(directory, message="drop email", previous=None, target=target)

    with pytest.raises(MigrationUnsupported):
        await runner.upgrade(load_chain(directory), allow_destructive=True)
    with pytest.raises((MigrationDestructive, MigrationUnsupported)):
        await runner.upgrade(load_chain(directory))
