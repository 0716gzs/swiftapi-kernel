"""UoW 语义：只读不提交、写必持久、对象出块仍可读。"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Mapped, mapped_column

from swiftapi.config.settings import Settings
from swiftapi.core.db.engine import create_database
from swiftapi.core.db.unit_of_work import UnitOfWork
from swiftapi.db import BaseModel, ShortText, TenantScopedModel, UUIDType


class Row(TenantScopedModel):
    __tablename__ = "uow_row"
    __module_schema__ = "uow"
    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(ShortText(32))


@pytest.fixture()
async def database(tmp_path: Path):
    settings = Settings(
        app={"env": "test"},
        database={"url": f"sqlite+aiosqlite:///{tmp_path}/uow.db"},
        docs={"enabled": False},
        observability={"log_level": "ERROR", "log_format": "json", "log_console": False},
    )
    db = create_database(settings)
    async with db.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.drop_all)
        await connection.run_sync(BaseModel.metadata.create_all)
    yield db
    await db.aclose()


async def test_read_only_does_not_commit(database, monkeypatch) -> None:
    commits: list[int] = []
    original = type(database.session_factory()).commit

    async def spy(self):  # type: ignore[no-untyped-def]
        commits.append(1)
        return await original(self)

    monkeypatch.setattr("sqlalchemy.ext.asyncio.AsyncSession.commit", spy)

    uow = UnitOfWork(database.session_factory)
    async with uow:
        await uow.session.execute(select(func.count()).select_from(Row))

    assert commits == [], "只读事务不应 COMMIT（PG 上等于一次 fsync）"


async def test_write_without_explicit_flush_persists(database) -> None:
    uow = UnitOfWork(database.session_factory)
    async with uow:
        uow.session.add(Row(name="kept"))

    async with database.session_factory() as session:
        total = (await session.execute(select(func.count()).select_from(Row))).scalar()
    assert total == 1, "只 add 不 flush 也必须落库"


async def test_objects_survive_leaving_block(database) -> None:
    async with database.session_factory() as session:
        session.add(Row(name="hello"))
        await session.commit()

    uow = UnitOfWork(database.session_factory)
    async with uow:
        row = (await uow.session.execute(select(Row))).scalar_one()
    assert row.name == "hello", "只读路径 close() 后已加载属性必须仍可访问"
