"""销售日报：只统计已付款及之后的订单（pending/cancelled 不计收入）。

按 **paid_at** 而不是 created_at 归属日期：昨天创建、今天支付的钱算今天的收入。
刻意不用 `date_trunc` / `strftime` 这类方言函数：在 Python 里按 UTC 日期聚合，
三种数据库行为一致（项目里禁止 `if dialect == ...` 分支）。
"""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select

from mall.apps.sales.model.order import Order
from mall.common.enums import OrderStatus
from swiftapi.core.db.unit_of_work import UnitOfWork
from swiftapi.core.errors.base import InvalidArgument

COUNTED_STATUSES = (
    OrderStatus.PAID.value,
    OrderStatus.SHIPPED.value,
    OrderStatus.COMPLETED.value,
)


class SalesReportService:
    def __init__(self, uow: UnitOfWork) -> None:
        self.uow = uow

    async def daily(self, *, tenant_id: UUID, days: int = 7) -> dict[str, object]:
        if not 1 <= days <= 90:
            raise InvalidArgument("days 必须在 1~90 之间")
        today = datetime.now(UTC).date()
        start_day = today - timedelta(days=days - 1)
        since = datetime.combine(start_day, datetime.min.time(), tzinfo=UTC)

        async with self.uow:
            rows = (
                await self.uow.session.execute(
                    select(Order.paid_at, Order.total_cents).where(
                        Order.tenant_id == tenant_id,
                        Order.deleted_at.is_(None),
                        Order.paid_at.is_not(None),
                        Order.paid_at >= since,
                        Order.status.in_(COUNTED_STATUSES),
                    )
                )
            ).all()

        buckets: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        for paid_at, total_cents in rows:
            assert paid_at is not None  # SQL 已过滤
            day = paid_at.astimezone(UTC).date().isoformat()
            buckets[day][0] += 1
            buckets[day][1] += int(total_cents)

        points = []
        for offset in range(days):
            day = (start_day + timedelta(days=offset)).isoformat()
            orders, revenue = buckets.get(day, [0, 0])
            points.append({"day": day, "orders": orders, "revenue_cents": revenue})

        return {
            "days": points,
            "total_orders": sum(item[0] for item in buckets.values()),
            "total_revenue_cents": sum(item[1] for item in buckets.values()),
        }


__all__ = ["SalesReportService"]
