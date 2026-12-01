"""商品数据访问：只做查询/写入，不含业务判断（业务在 service）。"""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from mall.apps.catalog.model.product import Product
from mall.common.enums import ProductStatus
from swiftapi.db import CRUDBase


class ProductCRUD(CRUDBase[Product]):
    async def get_by_sku(
        self, session: AsyncSession, sku: str, *, tenant_id: UUID
    ) -> Product | None:
        stmt = (
            select(Product)
            .where(Product.tenant_id == tenant_id, Product.sku == sku)
            .where(Product.deleted_at.is_(None))
        )
        return (await session.execute(stmt)).scalar_one_or_none()

    async def search(
        self,
        session: AsyncSession,
        *,
        tenant_id: UUID,
        keyword: str | None = None,
        status: ProductStatus | None = None,
        order_by: str | Sequence[str] | None = "-created_at",
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Product], int]:
        stmt = (
            select(Product)
            .where(Product.tenant_id == tenant_id, Product.deleted_at.is_(None))
        )
        if status is not None:
            stmt = stmt.where(Product.status == status.value)
        if keyword:
            pattern = f"%{keyword.strip()}%"
            stmt = stmt.where(or_(Product.name.ilike(pattern), Product.sku.ilike(pattern)))
        total = (
            await session.execute(select(func.count()).select_from(stmt.subquery()))
        ).scalar_one()
        rows = list(
            (await session.execute(self._sorted(stmt, order_by).limit(limit).offset(offset)))
            .scalars()
        )
        return rows, int(total)

    async def adjust_stock(
        self,
        session: AsyncSession,
        product_id: UUID,
        *,
        tenant_id: UUID,
        delta: int,
    ) -> bool:
        """原子调整库存：`stock + delta >= 0` 才执行（并发下不会卖成负数）。

        返回是否命中。SQLite 单写者下它退化成串行事务，语义不变。
        """
        stmt = (
            update(Product)
            .where(
                Product.id == product_id,
                Product.tenant_id == tenant_id,
                Product.deleted_at.is_(None),
                Product.stock + delta >= 0,
            )
            .values(stock=Product.stock + delta, version=Product.version + 1)
        )
        result = await session.execute(stmt)
        return bool(result.rowcount)

    async def reserve_for_order(
        self,
        session: AsyncSession,
        product_id: UUID,
        *,
        tenant_id: UUID,
        quantity: int,
    ) -> bool:
        """下单占用库存：只允许在售商品，且库存足够。"""
        stmt = (
            update(Product)
            .where(
                Product.id == product_id,
                Product.tenant_id == tenant_id,
                Product.deleted_at.is_(None),
                Product.status == ProductStatus.ON_SALE.value,
                Product.stock >= quantity,
            )
            .values(stock=Product.stock - quantity, version=Product.version + 1)
        )
        result = await session.execute(stmt)
        return bool(result.rowcount)

    async def load_for_order(
        self, session: AsyncSession, product_ids: Sequence[UUID], *, tenant_id: UUID
    ) -> dict[UUID, Product]:
        """批量取商品（一次查询，避免 N+1）。"""
        if not product_ids:
            return {}
        stmt = select(Product).where(
            Product.id.in_(list(product_ids)),
            Product.tenant_id == tenant_id,
            Product.deleted_at.is_(None),
        )
        rows = list((await session.execute(stmt)).scalars())
        return {row.id: row for row in rows}

    async def update_checked(
        self,
        session: AsyncSession,
        product_id: UUID,
        *,
        tenant_id: UUID,
        values: dict[str, object],
        expected_version: int,
    ) -> bool:
        """带版本条件的更新：`WHERE version = expected`，命中 0 行即被别人改过。

        ORM 的 `instance.version += 1` 只在单写者下可靠；条件 UPDATE 才是
        跨进程也成立的乐观锁（架构文档 §17.5.6）。
        """
        stmt = (
            update(Product)
            .where(
                Product.id == product_id,
                Product.tenant_id == tenant_id,
                Product.deleted_at.is_(None),
                Product.version == expected_version,
            )
            .values(**values, version=Product.version + 1)
        )
        result = await session.execute(stmt)
        return bool(result.rowcount)

    async def count_by_status(self, session: AsyncSession, *, tenant_id: UUID) -> dict[str, int]:
        stmt = (
            select(Product.status, func.count())
            .where(Product.tenant_id == tenant_id, Product.deleted_at.is_(None))
            .group_by(Product.status)
        )
        return {str(status): int(count) for status, count in (await session.execute(stmt)).all()}


__all__ = ["ProductCRUD"]
