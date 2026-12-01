"""商品契约：Create / Update / Out 三套模型不复用（复用必然泄漏字段）。"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import Field, StringConstraints

from mall.common.enums import ProductStatus
from swiftapi.core.validation.base import OutModel, StrictModel

Sku = Annotated[
    str,
    StringConstraints(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*$"),
]
Name = Annotated[str, StringConstraints(min_length=1, max_length=120)]
Description = Annotated[str, StringConstraints(max_length=2000)]
ImageUrl = Annotated[str, StringConstraints(max_length=255)]
PriceCents = Annotated[int, Field(ge=0, le=100_000_000, description="单价，单位：分")]
Stock = Annotated[int, Field(ge=0, le=1_000_000)]


class ProductCreate(StrictModel):
    sku: Sku
    name: Name
    description: Description | None = None
    price_cents: PriceCents
    stock: Stock = 0
    status: ProductStatus = ProductStatus.DRAFT


class ProductUpdate(StrictModel):
    """只允许改"商品资料"，库存/状态走专用接口（避免 PATCH 覆盖并发修改）。"""

    name: Name | None = None
    description: Description | None = None
    price_cents: PriceCents | None = None
    image_url: ImageUrl | None = None
    # 可选乐观锁：传了就要求库里 version 一致，否则 409（不传则 last-write-wins）
    version: Annotated[int, Field(ge=1)] | None = None


class ProductAdminUpdate(StrictModel):
    """后台编辑表单：不含 version（后台是人工核对后保存，语义是 last-write-wins）。"""

    name: Name | None = None
    description: Description | None = None
    price_cents: PriceCents | None = None
    image_url: ImageUrl | None = None


class ProductStockAdjust(StrictModel):
    delta: int = Field(ge=-1_000_000, le=1_000_000, description="正数入库，负数出库")
    reason: Annotated[str, StringConstraints(max_length=120)] | None = None


class ProductStats(OutModel):
    """按状态统计：显式契约，不用裸 dict（response_model 必须是模型）。"""

    draft: int = 0
    on_sale: int = 0
    off_sale: int = 0


class ProductOut(OutModel):
    id: UUID
    sku: str
    name: str
    description: str | None
    price_cents: int
    stock: int
    status: ProductStatus
    image_url: str | None
    version: int
    created_at: datetime
    updated_at: datetime


__all__ = [
    "ProductAdminUpdate",
    "ProductCreate",
    "ProductOut",
    "ProductStats",
    "ProductStockAdjust",
    "ProductUpdate",
]
