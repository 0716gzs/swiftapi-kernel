"""订单用例：下单、支付、取消、发货、完成。

三条硬规则在这里落地：
1. **价格与库存以服务端为准**：请求只带 product_id + quantity，金额由库里的价格快照算；
2. **状态迁移用条件 UPDATE**：并发支付/取消只有一个能成功，另一个 409；
3. **库存与事件同事务**：下单扣库存 + 写 outbox 在同一事务，回滚则都不发生。
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from mall.apps.catalog.crud.product import ProductCRUD
from mall.apps.catalog.model.product import Product
from mall.apps.sales.crud.order import OrderCRUD
from mall.apps.sales.model.order import Order, OrderItem
from mall.apps.sales.schema.order import OrderCancel, OrderCreate, OrderShip
from mall.common.enums import RESTOCKABLE, OrderStatus, ProductStatus, can_transition
from swiftapi.core.db.unit_of_work import UnitOfWork
from swiftapi.core.errors.base import Conflict, InvalidArgument, NotFound, PermissionDenied
from swiftapi.core.messaging.outbox import emit
from swiftapi.core.security.principal import Principal

ORDER_CREATED = "sales.order.created"
ORDER_PAID = "sales.order.paid"
ORDER_CANCELLED = "sales.order.cancelled"
ORDER_SHIPPED = "sales.order.shipped"
ORDER_COMPLETED = "sales.order.completed"

ORDERS = OrderCRUD(Order)
PRODUCTS = ProductCRUD(Product)


def _new_order_no() -> str:
    """`YYYYMMDD` + 12 位随机十六进制：可读、无中心序列、租户内唯一。"""
    return f"{datetime.now(UTC):%Y%m%d}{secrets.token_hex(6).upper()}"


class OrderService:
    def __init__(self, uow: UnitOfWork) -> None:
        self.uow = uow

    # ---------------- 下单 ----------------

    async def create(
        self, payload: OrderCreate, *, tenant_id: UUID, actor: Principal
    ) -> tuple[Order, list[OrderItem]]:
        async with self.uow:
            return await self.create_in_session(
                self.uow.session, payload, tenant_id=tenant_id, actor=actor
            )

    async def create_in_session(
        self,
        session: AsyncSession,
        payload: OrderCreate,
        *,
        tenant_id: UUID,
        actor: Principal,
    ) -> tuple[Order, list[OrderItem]]:
        """与幂等记录同事务写入（外部不要 commit）。"""
        wanted = self._merge_items(payload)
        products = await PRODUCTS.load_for_order(
            session, list(wanted), tenant_id=tenant_id
        )

        missing = [str(pid) for pid in wanted if pid not in products]
        if missing:
            raise InvalidArgument(f"商品不存在或已删除: {', '.join(missing)}")

        lines: list[OrderItem] = []
        total_cents = 0
        for product_id, quantity in wanted.items():
            product = products[product_id]
            if product.status != ProductStatus.ON_SALE.value:
                raise Conflict(f"商品 {product.sku} 未上架（status={product.status}）")
            reserved = await PRODUCTS.reserve_for_order(
                session, product_id, tenant_id=tenant_id, quantity=quantity
            )
            if not reserved:
                raise Conflict(f"商品 {product.sku} 库存不足")
            subtotal = product.price_cents * quantity
            total_cents += subtotal
            lines.append(
                OrderItem(
                    tenant_id=tenant_id,
                    product_id=product.id,
                    sku=product.sku,
                    name=product.name,
                    unit_price_cents=product.price_cents,
                    quantity=quantity,
                    subtotal_cents=subtotal,
                )
            )

        order = Order(
            tenant_id=tenant_id,
            order_no=_new_order_no(),
            customer_id=actor.subject,
            status=OrderStatus.PENDING.value,
            total_cents=total_cents,
            item_count=sum(item.quantity for item in lines),
            remark=payload.remark,
        )
        session.add(order)
        try:
            await session.flush()
        except IntegrityError as exc:  # 订单号撞车：极小概率，明确报冲突
            raise Conflict("订单号冲突，请重试") from exc
        for line in lines:
            line.order_id = order.id
            session.add(line)
        await session.flush()

        await emit(
            session,
            ORDER_CREATED,
            {
                "order_id": str(order.id),
                "order_no": order.order_no,
                "customer_id": str(order.customer_id),
                "total_cents": order.total_cents,
                "items": [{"sku": line.sku, "quantity": line.quantity} for line in lines],
            },
            tenant_id=tenant_id,
        )

        return order, lines

    @staticmethod
    def _merge_items(payload: OrderCreate) -> dict[UUID, int]:
        """同一商品出现多行时合并数量，避免重复扣库存与重复明细。"""
        merged: dict[UUID, int] = {}
        for item in payload.items:
            merged[item.product_id] = merged.get(item.product_id, 0) + item.quantity
        too_many = {str(pid): qty for pid, qty in merged.items() if qty > 999}
        if too_many:
            raise InvalidArgument(f"单个商品数量超限（最多 999）: {too_many}")
        return merged

    # ---------------- 状态迁移 ----------------

    async def pay(self, order_id: UUID, *, tenant_id: UUID, actor: Principal) -> Order:
        async with self.uow:
            order = await self._load_for_actor(
                self.uow.session, order_id, tenant_id=tenant_id, actor=actor
            )
            current = OrderStatus(order.status)
            if current is OrderStatus.PAID:
                return order  # 重复支付 = 幂等成功
            if not can_transition(current, OrderStatus.PAID):
                raise Conflict(f"订单 {order.order_no} 当前 {current.value}，不能支付")
            ok = await ORDERS.transition(
                self.uow.session,
                order.id,
                tenant_id=tenant_id,
                expected=current,
                target=OrderStatus.PAID,
                extra={"paid_at": datetime.now(UTC)},
            )
            if not ok:
                raise Conflict("订单状态已被其他请求修改，请刷新后重试")
            await self.uow.session.refresh(order)
            await emit(
                self.uow.session,
                ORDER_PAID,
                {"order_id": str(order.id), "order_no": order.order_no},
                tenant_id=tenant_id,
            )
        return order

    async def cancel(
        self,
        order_id: UUID,
        payload: OrderCancel,
        *,
        tenant_id: UUID,
        actor: Principal,
    ) -> Order:
        async with self.uow:
            order = await self._load_for_actor(
                self.uow.session, order_id, tenant_id=tenant_id, actor=actor
            )
            current = OrderStatus(order.status)
            if current is OrderStatus.CANCELLED:
                return order  # 幂等：重复取消不再归还库存
            if not can_transition(current, OrderStatus.CANCELLED):
                raise Conflict(f"订单 {order.order_no} 当前 {current.value}，不能取消")
            ok = await ORDERS.transition(
                self.uow.session,
                order.id,
                tenant_id=tenant_id,
                expected=current,
                target=OrderStatus.CANCELLED,
                extra={
                    "cancelled_at": datetime.now(UTC),
                    "cancel_reason": payload.reason,
                },
            )
            if not ok:
                raise Conflict("订单状态已被其他请求修改，请刷新后重试")
            restocked = current in RESTOCKABLE
            if restocked:
                items = await ORDERS.get_items(
                    self.uow.session, [order.id], tenant_id=tenant_id
                )
                for item in items:
                    await PRODUCTS.adjust_stock(
                        self.uow.session,
                        item.product_id,
                        tenant_id=tenant_id,
                        delta=item.quantity,
                    )
            await self.uow.session.refresh(order)
            await emit(
                self.uow.session,
                ORDER_CANCELLED,
                {
                    "order_id": str(order.id),
                    "order_no": order.order_no,
                    "restocked": restocked,
                    "reason": payload.reason,
                },
                tenant_id=tenant_id,
            )
        return order

    async def ship(
        self, order_id: UUID, payload: OrderShip, *, tenant_id: UUID, actor: Principal
    ) -> Order:
        if not actor.can("sales:manage"):
            raise PermissionDenied("只有运营/管理员可以发货")
        return await self._advance(
            order_id,
            tenant_id=tenant_id,
            expected=OrderStatus.PAID,
            target=OrderStatus.SHIPPED,
            event_type=ORDER_SHIPPED,
            extra={"shipped_at": datetime.now(UTC), "tracking_no": payload.tracking_no},
        )

    async def complete(self, order_id: UUID, *, tenant_id: UUID, actor: Principal) -> Order:
        if not actor.can("sales:manage"):
            raise PermissionDenied("只有运营/管理员可以确认完成")
        return await self._advance(
            order_id,
            tenant_id=tenant_id,
            expected=OrderStatus.SHIPPED,
            target=OrderStatus.COMPLETED,
            event_type=ORDER_COMPLETED,
            extra={"completed_at": datetime.now(UTC)},
        )

    async def _advance(
        self,
        order_id: UUID,
        *,
        tenant_id: UUID,
        expected: OrderStatus,
        target: OrderStatus,
        event_type: str,
        extra: dict[str, object],
    ) -> Order:
        async with self.uow:
            order = await ORDERS.get(self.uow.session, order_id, tenant_id=tenant_id)
            if order is None:
                raise NotFound(f"订单 {order_id} 不存在")
            current = OrderStatus(order.status)
            if current is target:
                raise Conflict(f"订单 {order.order_no} 已经是 {target.value}")
            if not can_transition(current, target):
                raise Conflict(f"订单 {order.order_no} 当前 {current.value}，不能变为 {target.value}")
            ok = await ORDERS.transition(
                self.uow.session,
                order.id,
                tenant_id=tenant_id,
                expected=current,
                target=target,
                extra=extra,
            )
            if not ok:
                raise Conflict("订单状态已被其他请求修改，请刷新后重试")
            await self.uow.session.refresh(order)
            await emit(
                self.uow.session,
                event_type,
                {"order_id": str(order.id), "order_no": order.order_no},
                tenant_id=tenant_id,
            )
        return order

    # ---------------- 读 ----------------

    async def list(
        self,
        *,
        tenant_id: UUID,
        actor: Principal,
        status: OrderStatus | None = None,
        keyword: str | None = None,
        sort: str = "-created_at",
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Order], int]:
        customer_id = None if actor.can("sales:manage") else actor.subject
        async with self.uow:
            return await ORDERS.search(
                self.uow.session,
                tenant_id=tenant_id,
                status=status,
                customer_id=customer_id,
                keyword=keyword,
                order_by=sort,
                limit=limit,
                offset=offset,
            )

    async def get_detail(
        self, order_id: UUID, *, tenant_id: UUID, actor: Principal
    ) -> tuple[Order, list[OrderItem]]:
        async with self.uow:
            order = await self._load_for_actor(
                self.uow.session, order_id, tenant_id=tenant_id, actor=actor
            )
            items = await ORDERS.get_items(
                self.uow.session, [order.id], tenant_id=tenant_id
            )
        return order, items

    async def _load_for_actor(
        self, session: AsyncSession, order_id: UUID, *, tenant_id: UUID, actor: Principal
    ) -> Order:
        order = await ORDERS.get(session, order_id, tenant_id=tenant_id)
        # 非本人订单返回 404（不暴露"存在但不属于你"）
        if order is None or (
            not actor.can("sales:manage") and order.customer_id != actor.subject
        ):
            raise NotFound(f"订单 {order_id} 不存在")
        return order


__all__ = [
    "ORDER_CANCELLED",
    "ORDER_COMPLETED",
    "ORDER_CREATED",
    "ORDER_PAID",
    "ORDER_SHIPPED",
    "OrderService",
]
