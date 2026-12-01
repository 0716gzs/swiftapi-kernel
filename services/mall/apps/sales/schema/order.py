"""订单契约：下单 / 取消 / 发货 / 输出。

下单请求只接收 `product_id + quantity`——价格、名称一律服务端快照，
客户端传来的价格永远不可信。
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import Field, StringConstraints

from mall.common.enums import OrderStatus
from swiftapi.core.validation.base import OutModel, StrictModel

Quantity = Annotated[int, Field(ge=1, le=999)]
Remark = Annotated[str, StringConstraints(max_length=500)]
Reason = Annotated[str, StringConstraints(max_length=200)]
TrackingNo = Annotated[str, StringConstraints(max_length=64)]


class OrderItemIn(StrictModel):
    product_id: UUID
    quantity: Quantity


class OrderCreate(StrictModel):
    items: Annotated[list[OrderItemIn], Field(min_length=1, max_length=50)]
    remark: Remark | None = None


class OrderCancel(StrictModel):
    reason: Reason | None = None


class OrderShip(StrictModel):
    tracking_no: TrackingNo | None = None


class OrderAdminUpdate(StrictModel):
    """后台编辑表单：只允许改备注/运单号，状态必须走业务接口（状态机不可绕过）。"""

    remark: Remark | None = None
    tracking_no: TrackingNo | None = None


class OrderItemOut(OutModel):
    id: UUID
    product_id: UUID
    sku: str
    name: str
    unit_price_cents: int
    quantity: int
    subtotal_cents: int


class OrderOut(OutModel):
    id: UUID
    order_no: str
    customer_id: UUID
    status: OrderStatus
    total_cents: int
    item_count: int
    remark: str | None
    tracking_no: str | None
    cancel_reason: str | None
    paid_at: datetime | None
    shipped_at: datetime | None
    completed_at: datetime | None
    cancelled_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime


class OrderDetailOut(OrderOut):
    items: list[OrderItemOut] = Field(default_factory=list)


__all__ = [
    "OrderAdminUpdate",
    "OrderCancel",
    "OrderCreate",
    "OrderDetailOut",
    "OrderItemIn",
    "OrderItemOut",
    "OrderOut",
    "OrderShip",
]
