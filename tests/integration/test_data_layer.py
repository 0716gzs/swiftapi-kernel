"""数据层：UoW 事务语义 + CRUD 租户隔离（架构文档 §10.5 / §17.6）。"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from uuid import UUID

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Mapped, mapped_column
from tests.conftest import database_url

from swiftapi.app.factory import build_app
from swiftapi.config.settings import Settings
from swiftapi.core.db.crud import CRUDBase
from swiftapi.core.db.engine import Database, create_database
from swiftapi.core.db.unit_of_work import UnitOfWork
from swiftapi.core.errors.base import AppError, TenantRequired, VersionConflict
from swiftapi.core.http import Depends
from swiftapi.db import (
    BaseModel,
    ShortText,
    SoftDeleteMixin,
    TenantScopedModel,
    TimestampMixin,
    UUIDType,
    VersionMixin,
)

TENANT_A = uuid.UUID("11111111-1111-1111-1111-111111111111")
TENANT_B = uuid.UUID("22222222-2222-2222-2222-222222222222")


class Widget(TenantScopedModel, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "widget"

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(ShortText(32), index=True)


class WidgetCRUD(CRUDBase[Widget]):
    pass


class Counter(TenantScopedModel, TimestampMixin, VersionMixin):
    __tablename__ = "counter"

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid.uuid4)
    value: Mapped[int] = mapped_column(default=0)


@pytest.fixture()
def settings(tmp_path) -> Settings:
    return Settings(
        app={"env": "test"},
        database={"url": database_url(tmp_path, "test")},
        observability={"log_level": "WARNING", "log_format": "console"},
        docs={"enabled": False},
        server={"request_timeout_s": 5.0},
    )


@pytest.fixture()
async def database(settings: Settings) -> AsyncIterator[Database]:
    db = create_database(settings)
    async with db.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.drop_all)
        await connection.run_sync(BaseModel.metadata.create_all)
    yield db
    await db.aclose()


@pytest.fixture()
def crud() -> WidgetCRUD:
    return WidgetCRUD(Widget)


async def _count(db: Database, tenant: UUID) -> int:
    async with db.session_factory() as session:
        rows = await session.execute(select(Widget).where(Widget.tenant_id == tenant))
        return len(list(rows.scalars()))


async def test_commit_persists(database: Database, crud: WidgetCRUD) -> None:
    uow = UnitOfWork(database.session_factory)
    async with uow:
        await crud.create(uow.session, {"name": "a"}, tenant_id=TENANT_A)
    assert await _count(database, TENANT_A) == 1


async def test_exception_rolls_back_everything(database: Database, crud: WidgetCRUD) -> None:
    uow = UnitOfWork(database.session_factory)
    with pytest.raises(RuntimeError):

        async with uow:
            await crud.create(uow.session, {"name": "ghost"}, tenant_id=TENANT_A)
            raise RuntimeError("业务失败")

    assert await _count(database, TENANT_A) == 0, "用例异常不得留下任何写入"


async def test_nested_uow_does_not_commit_early(database: Database, crud: WidgetCRUD) -> None:
    uow = UnitOfWork(database.session_factory)
    with pytest.raises(RuntimeError):

        async with uow:
            await crud.create(uow.session, {"name": "outer"}, tenant_id=TENANT_A)
            async with uow:
                await crud.create(uow.session, {"name": "inner"}, tenant_id=TENANT_A)
            raise RuntimeError("外层失败")

    assert await _count(database, TENANT_A) == 0


async def test_list_pagination_and_filter(database: Database, crud: WidgetCRUD) -> None:
    uow = UnitOfWork(database.session_factory)
    async with uow:
        for index in range(5):
            await crud.create(uow.session, {"name": f"w{index}"}, tenant_id=TENANT_A)

    async with database.session_factory() as session:
        rows, total = await crud.list(
            session, tenant_id=TENANT_A, order_by="-name", limit=2, offset=0
        )
        assert total == 5
        assert [row.name for row in rows] == ["w4", "w3"]

        filtered, filtered_total = await crud.list(
            session, tenant_id=TENANT_A, filters={"name": "w2"}
        )
        assert filtered_total == 1
        assert filtered[0].name == "w2"


async def test_unknown_filter_rejected(database: Database, crud: WidgetCRUD) -> None:
    async with database.session_factory() as session:
        with pytest.raises((ValueError, AppError)):
            await crud.list(session, tenant_id=TENANT_A, filters={"nope": 1})


async def test_tenant_fail_closed(crud: WidgetCRUD, database: Database) -> None:
    async with database.session_factory() as session:
        with pytest.raises(TenantRequired):
            await crud.list(session)
        with pytest.raises(TenantRequired):
            await crud.create(session, {"name": "x"})


async def test_tenant_isolation(database: Database, crud: WidgetCRUD) -> None:
    uow = UnitOfWork(database.session_factory)
    async with uow:
        created = await crud.create(uow.session, {"name": "a-only"}, tenant_id=TENANT_A)
        widget_id = created.id

    async with database.session_factory() as session:
        assert await crud.get(session, widget_id, tenant_id=TENANT_B) is None
        rows, total = await crud.list(session, tenant_id=TENANT_B)
        assert total == 0
        assert rows == []


async def test_soft_delete_hides_row(database: Database, crud: WidgetCRUD) -> None:
    uow = UnitOfWork(database.session_factory)
    async with uow:
        widget = await crud.create(uow.session, {"name": "gone"}, tenant_id=TENANT_A)
        await uow.session.flush()
        widget_id = widget.id
        await crud.delete(uow.session, widget)

    async with database.session_factory() as session:
        assert await crud.get(session, widget_id, tenant_id=TENANT_A) is None
        assert await crud.get(session, widget_id, tenant_id=TENANT_A, include_deleted=True)


async def test_end_to_end_route_with_uow(settings: Settings, database: Database) -> None:
    """DI → UoW → CRUD 的完整链路（评审 P0-1 的验收场景）。"""
    app = build_app(settings)
    crud = WidgetCRUD(Widget)

    @app.get("/widgets")
    async def list_widgets(uow: UnitOfWork = Depends("uow")) -> dict[str, object]:
        # 事务边界在用例层（service/路由的 handler 即最简用例），不在依赖里
        async with uow:
            rows, total = await crud.list(uow.session, tenant_id=TENANT_A)
        return {"total": total, "names": [row.name for row in rows]}

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/widgets")

    assert response.status_code == 200
    assert response.json() == {"total": 0, "names": []}


async def test_update_uses_optimistic_lock(database: Database) -> None:
    """两个会话读到同一 version，后写的必须 409，而不是静默覆盖。"""
    crud = CRUDBase(Counter)
    async with database.session_factory() as seed:
        row = await crud.create(seed, {"value": 1}, tenant_id=TENANT_A)
        await seed.commit()
        counter_id = row.id

    async with database.session_factory() as first, database.session_factory() as second:
        left = await crud.get(first, counter_id, tenant_id=TENANT_A)
        right = await crud.get(second, counter_id, tenant_id=TENANT_A)
        assert left is not None and right is not None

        updated = await crud.update(first, left, {"value": 2})
        await first.commit()
        assert updated.version == 2

        with pytest.raises(VersionConflict):
            await crud.update(second, right, {"value": 3})
        await second.rollback()
