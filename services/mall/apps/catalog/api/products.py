"""商品接口：只做 HTTP 适配（参数绑定 → 调 service → 组装响应）。"""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

import orjson

from mall.apps.catalog.schema.product import (
    ProductCreate,
    ProductOut,
    ProductStats,
    ProductStockAdjust,
    ProductUpdate,
)
from mall.apps.catalog.service.product import ProductService
from mall.common.enums import ProductStatus
from swiftapi.core.cache.base import CacheBackend
from swiftapi.core.cache.decorators import cached
from swiftapi.core.cache.keys import cache_key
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

router = Router(prefix="/products", tags=("catalog",))
ENDPOINT = "POST /catalog/products"

Uow = Annotated[UnitOfWork, Depends("uow")]
Cache = Annotated[CacheBackend, Depends("cache")]


def _service(uow: Uow) -> ProductService:
    return ProductService(uow)


def _detail_key(product_id: UUID) -> str:
    return cache_key("catalog", "product", str(product_id), variant="detail")


@router.post("", summary="创建商品", status_code=201, response_model=ProductOut)
async def create_product(
    payload: ProductCreate,
    request: Request,
    uow: Uow,
    principal: Annotated[Principal, Depends(require_permission("catalog:write"))],
    cache: Cache,
) -> Any:
    """支持 `Idempotency-Key`：同 key 同体重放，同 key 异体 409。"""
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

        row = await service.create_in_session(uow.session, payload, tenant_id=tenant_id)
        result = ProductOut.model_validate(row)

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


@router.get("", summary="商品列表", response_model=Page[ProductOut])
async def list_products(
    uow: Uow,
    principal: Annotated[Principal, Depends(require_permission("catalog:read"))],
    q: Annotated[str | None, Query(None, alias="q")] = None,
    status: Annotated[ProductStatus | None, Query()] = None,
    sort: Annotated[str, Query("-created_at")] = "-created_at",
    limit: Annotated[int, Query(20)] = 20,
    offset: Annotated[int, Query(0)] = 0,
) -> Page[ProductOut]:
    rows, total = await _service(uow).list(
        tenant_id=current_tenant_id(),
        keyword=q,
        status=status,
        order_by=sort,
        limit=limit,
        offset=offset,
    )
    return to_page(rows, total, limit=limit, offset=offset, schema=ProductOut)


@router.get("/stats", summary="商品状态统计", response_model=ProductStats)
async def product_stats(
    uow: Uow,
    principal: Annotated[Principal, Depends(require_permission("catalog:read"))],
) -> ProductStats:
    counts = await _service(uow).stats(tenant_id=current_tenant_id())
    return ProductStats(**counts)


@router.get("/{product_id}", summary="商品详情", response_model=ProductOut)
async def get_product(
    product_id: UUID,
    uow: Uow,
    principal: Annotated[Principal, Depends(require_permission("catalog:read"))],
    cache: Cache,
) -> ProductOut:
    tenant_id = current_tenant_id()
    service = _service(uow)

    async def _load() -> bytes:
        row = await service.get(product_id, tenant_id=tenant_id)
        return orjson.dumps(ProductOut.model_validate(row).model_dump(mode="json"))

    raw = await cached(cache, _detail_key(product_id), _load, ttl_s=60)
    return ProductOut.model_validate(orjson.loads(raw))


@router.patch("/{product_id}", summary="更新商品", response_model=ProductOut)
async def update_product(
    product_id: UUID,
    payload: ProductUpdate,
    uow: Uow,
    principal: Annotated[Principal, Depends(require_permission("catalog:write"))],
    cache: Cache,
) -> ProductOut:
    row = await _service(uow).update(product_id, payload, tenant_id=current_tenant_id())
    await cache.delete(_detail_key(product_id))
    return ProductOut.model_validate(row)


@router.delete("/{product_id}", summary="删除商品", status_code=204)
async def delete_product(
    product_id: UUID,
    uow: Uow,
    principal: Annotated[Principal, Depends(require_permission("catalog:write"))],
    cache: Cache,
) -> None:
    await _service(uow).delete(product_id, tenant_id=current_tenant_id())
    await cache.delete(_detail_key(product_id))


@router.post("/{product_id}/adjust-stock", summary="调整库存", response_model=ProductOut)
async def adjust_stock(
    product_id: UUID,
    payload: ProductStockAdjust,
    uow: Uow,
    principal: Annotated[Principal, Depends(require_permission("catalog:write"))],
    cache: Cache,
) -> ProductOut:
    row = await _service(uow).adjust_stock(
        product_id, payload, tenant_id=current_tenant_id()
    )
    await cache.delete(_detail_key(product_id))
    return ProductOut.model_validate(row)


@router.post("/{product_id}/publish", summary="上架", response_model=ProductOut)
async def publish_product(
    product_id: UUID,
    uow: Uow,
    principal: Annotated[Principal, Depends(require_permission("catalog:write"))],
    cache: Cache,
) -> ProductOut:
    row = await _service(uow).publish(product_id, tenant_id=current_tenant_id())
    await cache.delete(_detail_key(product_id))
    return ProductOut.model_validate(row)


@router.post("/{product_id}/off-sale", summary="下架", response_model=ProductOut)
async def off_sale_product(
    product_id: UUID,
    uow: Uow,
    principal: Annotated[Principal, Depends(require_permission("catalog:write"))],
    cache: Cache,
) -> ProductOut:
    row = await _service(uow).off_sale(product_id, tenant_id=current_tenant_id())
    await cache.delete(_detail_key(product_id))
    return ProductOut.model_validate(row)
