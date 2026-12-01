"""CRUD 基类：数据访问的唯一入口（架构文档 §8.4）。

三条硬约束：
1. **不含业务规则**：校验、事件、授权都在 service；
2. **不提交事务**：提交权归 UnitOfWork；
3. **租户过滤失败即拒绝**：租户表的任何查询都必须给出 tenant_id，
   给不出来就抛 `TenantRequired`（fail closed，不接受"忘了传"）。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, cast
from uuid import UUID

from pydantic import BaseModel as PydanticModel
from sqlalchemy import Select, func, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from swiftapi.core.db.base_model import BaseModel
from swiftapi.core.errors.base import InvalidArgument, NotFound, TenantRequired, VersionConflict
from swiftapi.core.observability.logging import CRUD_LOGGER, get_logger

MAX_LIMIT = 100

logger = get_logger(CRUD_LOGGER)


class CRUDBase[ModelT: BaseModel]:
    model: type[ModelT]

    def __init__(self, model: type[ModelT]) -> None:
        self.model = model
        self._entity: Any = model  # 动态列访问（mypy 无法推断 Mapped[]）
        self._columns = {column.name for column in model.__table__.columns}

    # ---------------- 租户 ----------------

    def _tenant_id(self, tenant_id: UUID | None) -> UUID | None:
        if self.model.__tenant_scoped__:
            if tenant_id is None:
                raise TenantRequired(
                    f"{self.model.__name__} 是租户表，查询必须提供 tenant_id（fail closed）"
                )
            return tenant_id
        return None

    def _scoped(self, stmt: Select[Any], tenant_id: UUID | None) -> Select[Any]:
        scoped_tenant = self._tenant_id(tenant_id)
        if scoped_tenant is None:
            return stmt
        return stmt.where(self._entity.tenant_id == scoped_tenant)

    def _filtered(self, stmt: Select[Any], filters: Mapping[str, Any] | None) -> Select[Any]:
        for key, value in (filters or {}).items():
            if key not in self._columns:
                raise InvalidArgument(f"未知过滤字段: {key}（{self.model.__name__}）")
            stmt = stmt.where(getattr(self._entity, key) == value)
        return stmt

    def _sorted(self, stmt: Select[Any], order_by: str | Sequence[str] | None) -> Select[Any]:
        if not order_by:
            return stmt
        clauses = [order_by] if isinstance(order_by, str) else list(order_by)
        for clause in clauses:
            descending = clause.startswith("-")
            name = clause[1:] if descending else clause
            if name not in self._columns:
                raise InvalidArgument(f"未知排序字段: {name}（{self.model.__name__}）")
            column = getattr(self._entity, name)
            stmt = stmt.order_by(column.desc() if descending else column.asc())
        return stmt

    def _not_deleted(self, stmt: Select[Any], include_deleted: bool) -> Select[Any]:
        if not include_deleted and "deleted_at" in self._columns:
            stmt = stmt.where(self._entity.deleted_at.is_(None))
        return stmt

    # ---------------- 读 ----------------

    async def get(
        self,
        session: AsyncSession,
        obj_id: Any,
        *,
        tenant_id: UUID | None = None,
        include_deleted: bool = False,
    ) -> ModelT | None:
        stmt = select(self.model).where(self._entity.id == obj_id)
        stmt = self._not_deleted(self._scoped(stmt, tenant_id), include_deleted)
        return (await session.execute(stmt)).scalar_one_or_none()

    async def get_or_raise(
        self,
        session: AsyncSession,
        obj_id: Any,
        *,
        tenant_id: UUID | None = None,
        include_deleted: bool = False,
    ) -> ModelT:
        instance = await self.get(
            session, obj_id, tenant_id=tenant_id, include_deleted=include_deleted
        )
        if instance is None:
            raise NotFound(f"{self.model.__name__} {obj_id} 不存在")
        return instance

    async def list(
        self,
        session: AsyncSession,
        *,
        tenant_id: UUID | None = None,
        filters: Mapping[str, Any] | None = None,
        order_by: str | Sequence[str] | None = None,
        limit: int = 20,
        offset: int = 0,
        include_deleted: bool = False,
    ) -> tuple[list[ModelT], int]:
        limit = max(1, min(limit, MAX_LIMIT))
        offset = max(0, offset)
        base = select(self.model)
        base = self._not_deleted(self._scoped(base, tenant_id), include_deleted)
        base = self._filtered(base, filters)

        total = (
            await session.execute(select(func.count()).select_from(base.subquery()))
        ).scalar_one()
        page_stmt = self._sorted(base, order_by).limit(limit).offset(offset)
        rows = list((await session.execute(page_stmt)).scalars())
        return rows, int(total)

    async def exists(self, session: AsyncSession, **filters: Any) -> bool:
        tenant_id = filters.pop("tenant_id", None)
        stmt = self._filtered(select(self.model), filters)
        stmt = self._scoped(stmt, tenant_id).limit(1)
        return (await session.execute(stmt)).first() is not None

    # ---------------- 写 ----------------

    async def create(
        self,
        session: AsyncSession,
        values: Mapping[str, Any] | PydanticModel,
        *,
        tenant_id: UUID | None = None,
    ) -> ModelT:
        data = (
            values.model_dump(exclude_unset=True)
            if isinstance(values, PydanticModel)
            else dict(values)
        )
        unknown = set(data) - self._columns
        if unknown:
            raise InvalidArgument(f"未知字段: {sorted(unknown)}（{self.model.__name__}）")
        scoped_tenant = self._tenant_id(tenant_id)
        if scoped_tenant is not None:
            data.setdefault("tenant_id", scoped_tenant)
        instance = self.model(**data)
        session.add(instance)
        await session.flush()
        logger.info(
            "crud.create",
            model=self.model.__name__,
            id=str(getattr(instance, "id", "")),
            tenant_id=str(tenant_id) if tenant_id else None,
            fields=sorted(data),
        )
        return instance

    async def update(
        self,
        session: AsyncSession,
        instance: ModelT,
        values: Mapping[str, Any] | PydanticModel,
    ) -> ModelT:
        data = (
            values.model_dump(exclude_unset=True)
            if isinstance(values, PydanticModel)
            else dict(values)
        )
        protected = {"id", "tenant_id", "created_at", "version"}
        unknown = set(data) - self._columns
        if unknown:
            raise InvalidArgument(f"未知字段: {sorted(unknown)}（{self.model.__name__}）")
        data = {key: value for key, value in data.items() if key not in protected}

        if "version" in self._columns:
            # 乐观锁：`WHERE version = 读取时的值`，0 行即并发冲突。
            # 只靠 ORM setattr + flush 是 last-write-wins，会静默覆盖别人的修改。
            current = cast(Any, instance)
            expected = int(current.version)
            conditions = [self._entity.id == current.id]
            if "tenant_id" in self._columns:
                conditions.append(self._entity.tenant_id == current.tenant_id)
            statement = (
                update(self.model)
                .where(*conditions, self._entity.version == expected)
                .values(**data, version=expected + 1)
            )
            result = await session.execute(statement)
            if not cast(CursorResult[Any], result).rowcount:
                raise VersionConflict(
                    f"{self.model.__name__} {getattr(instance, 'id', '')} 已被其他请求修改"
                    f"（期望 version={expected}）"
                )
            await session.refresh(instance)
        else:
            for key, value in data.items():
                setattr(instance, key, value)
            await session.flush()

        logger.info(
            "crud.update",
            model=self.model.__name__,
            id=str(getattr(instance, "id", "")),
            fields=sorted(data),
        )
        return instance

    async def delete(self, session: AsyncSession, instance: ModelT, *, soft: bool = True) -> None:
        if soft and "deleted_at" in self._columns:
            from datetime import UTC, datetime

            cast(Any, instance).deleted_at = datetime.now(UTC)
            await session.flush()
            logger.info(
                "crud.soft_delete",
                model=self.model.__name__,
                id=str(getattr(instance, "id", "")),
            )
            return
        await session.delete(instance)
        await session.flush()
        logger.info(
            "crud.delete",
            model=self.model.__name__,
            id=str(getattr(instance, "id", "")),
        )


__all__ = ["MAX_LIMIT", "CRUDBase"]
