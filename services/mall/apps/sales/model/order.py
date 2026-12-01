"""订单模型：主表 + 明细 + 平台级事件流水。

三个形态各一个：
- `Order` / `OrderItem`：租户表（自动 tenant_id + 查询过滤）；
- `OrderEvent`：平台表（事件消费落库，允许跨租户查询，显式声明 tenant_id）。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from mall.common.enums import OrderStatus
from swiftapi.db import (
    BaseModel,
    JSONType,
    LongText,
    ShortText,
    SoftDeleteMixin,
    TenantScopedModel,
    TimestampMixin,
    TZDateTime,
    UUIDType,
    VersionMixin,
)


class Order(TenantScopedModel, TimestampMixin, SoftDeleteMixin, VersionMixin):
    __tablename__ = "order"
    __module_schema__ = "sales"

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid.uuid4)
    order_no: Mapped[str] = mapped_column(ShortText(32))
    customer_id: Mapped[UUID] = mapped_column(UUIDType, index=True)
    status: Mapped[str] = mapped_column(
        ShortText(16), default=OrderStatus.PENDING.value, index=True
    )
    total_cents: Mapped[int] = mapped_column(default=0)
    item_count: Mapped[int] = mapped_column(default=0)
    remark: Mapped[str | None] = mapped_column(LongText(), nullable=True, default=None)
    tracking_no: Mapped[str | None] = mapped_column(ShortText(64), nullable=True, default=None)
    cancel_reason: Mapped[str | None] = mapped_column(ShortText(200), nullable=True, default=None)
    paid_at: Mapped[datetime | None] = mapped_column(TZDateTime, nullable=True, default=None)
    shipped_at: Mapped[datetime | None] = mapped_column(TZDateTime, nullable=True, default=None)
    completed_at: Mapped[datetime | None] = mapped_column(TZDateTime, nullable=True, default=None)
    cancelled_at: Mapped[datetime | None] = mapped_column(TZDateTime, nullable=True, default=None)

    __table_args__ = (
        UniqueConstraint("tenant_id", "order_no", name="uq_order_tenant_no"),
        Index("ix_order_tenant_status_created", "tenant_id", "status", "created_at"),
        Index("ix_order_tenant_customer", "tenant_id", "customer_id"),
    )

    def __repr__(self) -> str:
        return f"<Order {self.order_no} {self.status} total={self.total_cents}>"


class OrderItem(TenantScopedModel, TimestampMixin):
    __tablename__ = "order_item"
    __module_schema__ = "sales"

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid.uuid4)
    order_id: Mapped[UUID] = mapped_column(UUIDType)
    product_id: Mapped[UUID] = mapped_column(UUIDType)
    sku: Mapped[str] = mapped_column(ShortText(64))
    name: Mapped[str] = mapped_column(ShortText(120))
    unit_price_cents: Mapped[int] = mapped_column()
    quantity: Mapped[int] = mapped_column()
    subtotal_cents: Mapped[int] = mapped_column()

    __table_args__ = (
        Index("ix_order_item_tenant_order", "tenant_id", "order_id"),
        Index("ix_order_item_product", "tenant_id", "product_id"),
    )

    def __repr__(self) -> str:
        return f"<OrderItem {self.sku} x{self.quantity}>"


class OrderEvent(BaseModel, TimestampMixin):
    """事件流水：消费 Outbox 事件后落库（平台视角，允许跨租户查询）。"""

    __tablename__ = "order_event"
    __module_schema__ = "platform"
    __allow_tenant_column__ = True

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid.uuid4)
    event_id: Mapped[UUID] = mapped_column(UUIDType, index=True)
    event_type: Mapped[str] = mapped_column(ShortText(128), index=True)
    order_id: Mapped[str] = mapped_column(ShortText(64), index=True)
    tenant_id: Mapped[UUID | None] = mapped_column(UUIDType, nullable=True, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONType)

    __table_args__ = (
        # 同一事件被重复投递时只留一条流水（消费幂等的第二道保险）
        UniqueConstraint("event_id", "event_type", name="uq_order_event_event"),
    )

    def __repr__(self) -> str:
        return f"<OrderEvent {self.event_type} {self.order_id}>"
