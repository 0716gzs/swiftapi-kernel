"""商品用例：事务边界、状态机、事件都在这一层。

约定（README §1）：
- 一个用例一个 `async with uow:`；路由不写业务分支；
- 事件用 `emit()` 写在同一事务里，业务成功事件一定在，业务回滚事件一定没；
- 库存变更走条件 UPDATE，不做"先查后写"（读-改-写会超卖）。
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from mall.apps.catalog.crud.product import ProductCRUD
from mall.apps.catalog.model.product import Product
from mall.apps.catalog.schema.product import (
    ProductCreate,
    ProductStockAdjust,
    ProductUpdate,
)
from mall.common.enums import ProductStatus
from swiftapi.core.db.unit_of_work import UnitOfWork
from swiftapi.core.errors.base import Conflict, InvalidArgument, NotFound, VersionConflict
from swiftapi.core.messaging.outbox import emit

PRODUCT_CREATED = "catalog.product.created"
PRODUCT_UPDATED = "catalog.product.updated"
PRODUCT_DELETED = "catalog.product.deleted"
PRODUCT_PUBLISHED = "catalog.product.published"
PRODUCT_OFF_SALE = "catalog.product.off_sale"
PRODUCT_STOCK_ADJUSTED = "catalog.product.stock_adjusted"

_EDITABLE_STATUS = frozenset({ProductStatus.DRAFT, ProductStatus.OFF_SALE})


class ProductService:
    def __init__(self, uow: UnitOfWork) -> None:
        self.uow = uow
        self.crud = ProductCRUD(Product)

    # ---------------- 写 ----------------

    async def create(self, payload: ProductCreate, *, tenant_id: UUID) -> Product:
        async with self.uow:
            return await self.create_in_session(
                self.uow.session, payload, tenant_id=tenant_id
            )

    async def create_in_session(
        self,
        session: AsyncSession,
        payload: ProductCreate,
        *,
        tenant_id: UUID,
    ) -> Product:
        """与幂等记录同事务写入（外部不要 commit）。"""
        if await self.crud.get_by_sku(session, payload.sku, tenant_id=tenant_id) is not None:
            raise Conflict(f"SKU 已存在: {payload.sku}")
        data = payload.model_dump()
        data["status"] = payload.status.value
        try:
            row = await self.crud.create(session, data, tenant_id=tenant_id)
        except IntegrityError as exc:
            # 并发创建同一 SKU：唯一索引是最终裁决者
            raise Conflict(f"SKU 已存在: {payload.sku}") from exc
        await emit(
            session,
            PRODUCT_CREATED,
            {"product_id": str(row.id), "sku": row.sku, "price_cents": row.price_cents},
            tenant_id=tenant_id,
        )
        return row

    async def update(
        self, product_id: UUID, payload: ProductUpdate, *, tenant_id: UUID
    ) -> Product:
        async with self.uow:
            row = await self.crud.get(self.uow.session, product_id, tenant_id=tenant_id)
            if row is None:
                raise NotFound(f"商品 {product_id} 不存在")
            values = payload.model_dump(exclude_unset=True)
            expected_version = values.pop("version", None)
            if not values:
                return row
            if expected_version is not None:
                ok = await self.crud.update_checked(
                    self.uow.session,
                    row.id,
                    tenant_id=tenant_id,
                    values=values,
                    expected_version=expected_version,
                )
                if not ok:
                    raise VersionConflict(
                        f"商品 {row.sku} 已被其他请求修改（期望 version={expected_version}）"
                    )
                await self.uow.session.refresh(row)
            else:
                await self.crud.update(self.uow.session, row, values)
            await emit(
                self.uow.session,
                PRODUCT_UPDATED,
                {"product_id": str(row.id), "fields": sorted(values)},
                tenant_id=tenant_id,
            )
        return row

    async def adjust_stock(
        self, product_id: UUID, payload: ProductStockAdjust, *, tenant_id: UUID
    ) -> Product:
        if payload.delta == 0:
            raise InvalidArgument("delta 不能为 0")
        async with self.uow:
            ok = await self.crud.adjust_stock(
                self.uow.session, product_id, tenant_id=tenant_id, delta=payload.delta
            )
            if not ok:
                row = await self.crud.get(self.uow.session, product_id, tenant_id=tenant_id)
                if row is None:
                    raise NotFound(f"商品 {product_id} 不存在")
                raise Conflict(f"库存不足：当前 {row.stock}，本次需要 {-payload.delta}")
            row = await self.crud.get(self.uow.session, product_id, tenant_id=tenant_id)
            assert row is not None  # 条件更新命中即存在
            await emit(
                self.uow.session,
                PRODUCT_STOCK_ADJUSTED,
                {
                    "product_id": str(row.id),
                    "sku": row.sku,
                    "delta": payload.delta,
                    "stock": row.stock,
                    "reason": payload.reason,
                },
                tenant_id=tenant_id,
            )
        return row

    async def publish(self, product_id: UUID, *, tenant_id: UUID) -> Product:
        return await self._change_status(
            product_id,
            tenant_id=tenant_id,
            target=ProductStatus.ON_SALE,
            event_type=PRODUCT_PUBLISHED,
        )

    async def off_sale(self, product_id: UUID, *, tenant_id: UUID) -> Product:
        return await self._change_status(
            product_id,
            tenant_id=tenant_id,
            target=ProductStatus.OFF_SALE,
            event_type=PRODUCT_OFF_SALE,
        )

    async def _change_status(
        self, product_id: UUID, *, tenant_id: UUID, target: ProductStatus, event_type: str
    ) -> Product:
        async with self.uow:
            row = await self.crud.get(self.uow.session, product_id, tenant_id=tenant_id)
            if row is None:
                raise NotFound(f"商品 {product_id} 不存在")
            current = ProductStatus(row.status)
            if current is target:
                raise Conflict(f"商品 {row.sku} 已经是 {target.value}")
            if target is ProductStatus.ON_SALE and current not in _EDITABLE_STATUS:
                raise Conflict(f"商品 {row.sku} 处于 {current.value}，不能上架")
            if target is ProductStatus.OFF_SALE and current is not ProductStatus.ON_SALE:
                raise Conflict(f"商品 {row.sku} 处于 {current.value}，不能下架")
            changed = await self.crud.update_checked(
                self.uow.session,
                row.id,
                tenant_id=tenant_id,
                values={"status": target.value},
                expected_version=row.version,
            )
            if not changed:
                raise VersionConflict(f"商品 {row.sku} 状态已被其他请求修改")
            await self.uow.session.refresh(row)
            await emit(
                self.uow.session,
                event_type,
                {"product_id": str(row.id), "sku": row.sku, "from": current.value},
                tenant_id=tenant_id,
            )
        return row

    async def delete(self, product_id: UUID, *, tenant_id: UUID) -> None:
        async with self.uow:
            row = await self.crud.get(self.uow.session, product_id, tenant_id=tenant_id)
            if row is None:
                raise NotFound(f"商品 {product_id} 不存在")
            if row.status == ProductStatus.ON_SALE.value:
                raise Conflict("在售商品不能删除，请先下架")
            await self.crud.delete(self.uow.session, row)
            await emit(
                self.uow.session,
                PRODUCT_DELETED,
                {"product_id": str(row.id), "sku": row.sku},
                tenant_id=tenant_id,
            )

    # ---------------- 读 ----------------

    async def list(
        self,
        *,
        tenant_id: UUID,
        keyword: str | None = None,
        status: ProductStatus | None = None,
        order_by: str = "-created_at",
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Product], int]:
        async with self.uow:
            return await self.crud.search(
                self.uow.session,
                tenant_id=tenant_id,
                keyword=keyword,
                status=status,
                order_by=order_by,
                limit=limit,
                offset=offset,
            )

    async def get(self, product_id: UUID, *, tenant_id: UUID) -> Product:
        async with self.uow:
            row = await self.crud.get(self.uow.session, product_id, tenant_id=tenant_id)
        if row is None:
            raise NotFound(f"商品 {product_id} 不存在")
        return row

    async def stats(self, *, tenant_id: UUID) -> dict[str, int]:
        async with self.uow:
            return await self.crud.count_by_status(self.uow.session, tenant_id=tenant_id)


__all__ = [
    "PRODUCT_CREATED",
    "PRODUCT_DELETED",
    "PRODUCT_OFF_SALE",
    "PRODUCT_PUBLISHED",
    "PRODUCT_STOCK_ADJUSTED",
    "PRODUCT_UPDATED",
    "ProductService",
]
