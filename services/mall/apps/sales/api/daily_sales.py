"""销售日报接口（由 `swiftapi new endpoint ... --app sales` 生成后实现）。

路由相对于 `/api/v1/sales`，因此这里只写 `/reports/daily`。
"""

from __future__ import annotations

from typing import Annotated

from mall.apps.sales.schema.report import DailySalesReport
from mall.apps.sales.service.report import SalesReportService
from swiftapi.core.http import Depends, Query, Router
from swiftapi.core.security.principal import Principal, require_permission
from swiftapi.core.tenant.context import current_tenant_id
from swiftapi.db import UnitOfWork

router = Router(prefix="", tags=("sales",))


@router.get(
    "/reports/daily",
    summary="销售日报",
    status_code=200,
    response_model=DailySalesReport,
)
async def daily_sales(
    uow: Annotated[UnitOfWork, Depends("uow")],
    principal: Annotated[Principal, Depends(require_permission("sales:manage"))],
    days: Annotated[int, Query(7)] = 7,
) -> DailySalesReport:
    """按 UTC 自然日统计已付款/已发货/已完成订单的笔数与金额。"""
    result = await SalesReportService(uow).daily(
        tenant_id=current_tenant_id(), days=days
    )
    return DailySalesReport.model_validate(result)
