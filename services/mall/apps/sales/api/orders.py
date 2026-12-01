"""订单接口：HTTP 适配 + 幂等 + 组装明细。"""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from mall.apps.sales.model.order import Order, OrderItem
from mall.apps.sales.schema.order import (
    OrderCancel,
    OrderCreate,
    OrderDetailOut,
    OrderItemOut,
    OrderOut,
    OrderShip,
)
from mall.apps.sales.service.order import OrderService
from mall.common.enums import OrderStatus
from swiftapi.core.http import Depends, Query, Request, Router
from swiftapi.core.http.idempotency import HEADER as IDEMPOTENCY_HEADER
from swiftapi.core.http.idempotency import (
    hash_payload,
    load_replay,
    remember,
    replay_response,
)
from swiftapi.core.http.pagination import Page, to_page
from swiftapi.core.security.principal import Principal, require_permission
from swiftapi.core.tenant.context import current_tenant_id
from swiftapi.db import UnitOfWork

router = Router(prefix="/orders", tags=("sales",))
ENDPOINT = "POST /sales/orders"

Uow = Annotated[UnitOfWork, Depends("uow")]


def _service(uow: Uow) -> OrderService:
    return OrderService(uow)


def _detail(order: Order, items: list[OrderItem]) -> OrderDetailOut:
    base = OrderOut.model_validate(order).model_dump()
    base["items"] = [
        OrderItemOut.model_validate(item).model_dump() for item in items
    ]
    return OrderDetailOut.model_validate(base)


@router.post("", summary="创建订单", status_code=201, response_model=OrderDetailOut)
async def create_order(
    payload: OrderCreate,
    request: Request,
    uow: Uow,
    principal: Annotated[Principal, Depends(require_permission("sales:write"))],
) -> Any:
    """支持 `Idempotency-Key`：网络重试/用户双击不会重复扣库存、重复下单。"""
    tenant_id = current_tenant_id()
    key = request.headers.get(IDEMPOTENCY_HEADER)
    service = _service(uow)

    async with uow:
        fingerprint = hash_payload(payload) if key else ""
        if key:
            replay = await load_replay(
                uow.session,
                tenant_id=tenant_id,
                key=key,
                endpoint=ENDPOINT,
                request_hash=fingerprint,
            )
            if replay is not None:
                return replay_response(replay)

        order, items = await service.create_in_session(
            uow.session, payload, tenant_id=tenant_id, actor=principal
        )
        result = _detail(order, items)

        if key:
            await remember(
                uow.session,
                tenant_id=tenant_id,
                key=key,
                endpoint=ENDPOINT,
                request_hash=fingerprint,
                status_code=201,
                body=result.model_dump(mode="json"),
            )

    return result


@router.get("", summary="订单列表", response_model=Page[OrderOut])
async def list_orders(
    uow: Uow,
    principal: Annotated[Principal, Depends(require_permission("sales:read"))],
    status: Annotated[OrderStatus | None, Query()] = None,
    q: Annotated[str | None, Query()] = None,
    sort: Annotated[str, Query("-created_at")] = "-created_at",
    limit: Annotated[int, Query(20)] = 20,
    offset: Annotated[int, Query(0)] = 0,
) -> Page[OrderOut]:
    rows, total = await _service(uow).list(
        tenant_id=current_tenant_id(),
        actor=principal,
        status=status,
        keyword=q,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    return to_page(rows, total, limit=limit, offset=offset, schema=OrderOut)


@router.get("/{order_id}", summary="订单详情", response_model=OrderDetailOut)
async def get_order(
    order_id: UUID,
    uow: Uow,
    principal: Annotated[Principal, Depends(require_permission("sales:read"))],
) -> OrderDetailOut:
    order, items = await _service(uow).get_detail(
        order_id, tenant_id=current_tenant_id(), actor=principal
    )
    return _detail(order, items)


@router.post("/{order_id}/pay", summary="支付订单", response_model=OrderOut)
async def pay_order(
    order_id: UUID,
    uow: Uow,
    principal: Annotated[Principal, Depends(require_permission("sales:write"))],
) -> OrderOut:
    order = await _service(uow).pay(
        order_id, tenant_id=current_tenant_id(), actor=principal
    )
    return OrderOut.model_validate(order)


@router.post("/{order_id}/cancel", summary="取消订单", response_model=OrderOut)
async def cancel_order(
    order_id: UUID,
    payload: OrderCancel,
    uow: Uow,
    principal: Annotated[Principal, Depends(require_permission("sales:write"))],
) -> OrderOut:
    order = await _service(uow).cancel(
        order_id, payload, tenant_id=current_tenant_id(), actor=principal
    )
    return OrderOut.model_validate(order)


@router.post("/{order_id}/ship", summary="订单发货", response_model=OrderOut)
async def ship_order(
    order_id: UUID,
    payload: OrderShip,
    uow: Uow,
    principal: Annotated[Principal, Depends(require_permission("sales:manage"))],
) -> OrderOut:
    order = await _service(uow).ship(
        order_id, payload, tenant_id=current_tenant_id(), actor=principal
    )
    return OrderOut.model_validate(order)


@router.post("/{order_id}/complete", summary="确认完成", response_model=OrderOut)
async def complete_order(
    order_id: UUID,
    uow: Uow,
    principal: Annotated[Principal, Depends(require_permission("sales:manage"))],
) -> OrderOut:
    order = await _service(uow).complete(
        order_id, tenant_id=current_tenant_id(), actor=principal
    )
    return OrderOut.model_validate(order)
