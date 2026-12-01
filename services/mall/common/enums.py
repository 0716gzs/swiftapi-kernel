"""领域枚举：模型、契约、服务共用（不依赖 ORM，避免循环导入）。"""

from __future__ import annotations

from enum import StrEnum


class ProductStatus(StrEnum):
    DRAFT = "draft"          # 草稿：可以改价改库存，不可下单
    ON_SALE = "on_sale"      # 在售：可下单
    OFF_SALE = "off_sale"    # 下架：不可下单，库存保留


class OrderStatus(StrEnum):
    PENDING = "pending"      # 待支付：占用库存
    PAID = "paid"            # 已支付
    SHIPPED = "shipped"      # 已发货
    COMPLETED = "completed"  # 已完成
    CANCELLED = "cancelled"  # 已取消：库存已归还


#: 状态机：只允许这里列出的迁移。service 是唯一执行者。
ORDER_TRANSITIONS: dict[OrderStatus, frozenset[OrderStatus]] = {
    OrderStatus.PENDING: frozenset({OrderStatus.PAID, OrderStatus.CANCELLED}),
    OrderStatus.PAID: frozenset({OrderStatus.SHIPPED, OrderStatus.CANCELLED}),
    OrderStatus.SHIPPED: frozenset({OrderStatus.COMPLETED}),
    OrderStatus.COMPLETED: frozenset(),
    OrderStatus.CANCELLED: frozenset(),
}

#: 还能归还库存的状态：只有未发货的订单取消才回滚库存。
RESTOCKABLE: frozenset[OrderStatus] = frozenset({OrderStatus.PENDING, OrderStatus.PAID})


def can_transition(current: OrderStatus, target: OrderStatus) -> bool:
    return target in ORDER_TRANSITIONS.get(current, frozenset())


__all__ = [
    "ORDER_TRANSITIONS",
    "RESTOCKABLE",
    "OrderStatus",
    "ProductStatus",
    "can_transition",
]
