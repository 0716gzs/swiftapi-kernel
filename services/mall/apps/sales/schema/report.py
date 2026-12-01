"""销售日报契约。"""

from __future__ import annotations

from swiftapi.core.validation.base import OutModel


class DailySalesPoint(OutModel):
    day: str  # YYYY-MM-DD（UTC）
    orders: int
    revenue_cents: int


class DailySalesReport(OutModel):
    days: list[DailySalesPoint]
    total_orders: int
    total_revenue_cents: int


__all__ = ["DailySalesPoint", "DailySalesReport"]
