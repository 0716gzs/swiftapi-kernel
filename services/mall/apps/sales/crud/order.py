"""订单数据访问：查询、明细批量读取、状态条件更新。"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from mall.apps.sales.model.order import Order, OrderItem
from mall.common.enums import OrderStatus
from swiftapi.db import CRUDBase


class OrderCRUD(CRUDBase[Order]):
    async def search(
        self,
        session: AsyncSession,
        *,
        tenant_id: UUID,
        status: OrderStatus | None = None,
        customer_id: UUID | None = None,
        keyword: str | None = None,
        order_by: str = "-created_at",
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Order], int]:
        stmt = select(Order).where(
            Order.tenant_id == tenant_id, Order.deleted_at.is_(None)
        )
        if status is not None:
            stmt = stmt.where(Order.status == status.value)
        if customer_id is not None:
            stmt = stmt.where(Order.customer_id == customer_id)
        if keyword:
            stmt = stmt.where(Order.order_no.ilike(f"%{keyword.strip()}%"))
        total = (
            await session.execute(select(func.count()).select_from(stmt.subquery()))
        ).scalar_one()
        rows = list(
            (await session.execute(self._sorted(stmt, order_by).limit(limit).offset(offset)))
            .scalars()
        )
        return rows, int(total)

    async def get_items(
        self, session: AsyncSession, order_ids: list[UUID], *, tenant_id: UUID
    ) -> list[OrderItem]:
        if not order_ids:
            return []
        stmt = (
            select(OrderItem)
            .where(OrderItem.tenant_id == tenant_id, OrderItem.order_id.in_(order_ids))
            .order_by(OrderItem.created_at, OrderItem.id)
        )
        return list((await session.execute(stmt)).scalars())

    async def transition(
        self,
        session: AsyncSession,
        order_id: UUID,
        *,
        tenant_id: UUID,
        expected: OrderStatus,
        target: OrderStatus,
        extra: dict[str, Any] | None = None,
    ) -> bool:
        """条件状态迁移：`WHERE status = expected`，命中 0 行说明状态已变。

        并发下两个"支付"请求只有一个能命中，另一个拿到 409——
        比"先查后写"更可靠（读-改-写会双写）。
        """
        values: dict[str, Any] = {"status": target.value, "version": Order.version + 1}
        values.update(extra or {})
        stmt = (
            update(Order)
            .where(
                Order.id == order_id,
                Order.tenant_id == tenant_id,
                Order.deleted_at.is_(None),
                Order.status == expected.value,
            )
            .values(**values)
        )
        result = await session.execute(stmt)
        return bool(result.rowcount)


__all__ = ["OrderCRUD"]
