"""商品模型：租户表（TenantScopedModel）+ 时间戳 + 软删 + 乐观锁。

金额用**整数分**：`price_cents=1999` 表示 19.99 元。
不用 float 是硬规则（二进制浮点无法精确表示 0.1），也不用 Decimal 是为了
让 JSON / 前端 / 数据库三处表示一致。
"""

from __future__ import annotations

import uuid
from uuid import UUID

from sqlalchemy import CheckConstraint, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from mall.common.enums import ProductStatus
from swiftapi.db import (
    LongText,
    ShortText,
    SoftDeleteMixin,
    TenantScopedModel,
    TimestampMixin,
    UUIDType,
    VersionMixin,
)


class Product(TenantScopedModel, TimestampMixin, SoftDeleteMixin, VersionMixin):
    __tablename__ = "product"
    __module_schema__ = "catalog"

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid.uuid4)
    sku: Mapped[str] = mapped_column(ShortText(64), doc="租户内唯一的商品编码")
    name: Mapped[str] = mapped_column(ShortText(120), index=True)
    description: Mapped[str | None] = mapped_column(LongText(), nullable=True, default=None)
    price_cents: Mapped[int] = mapped_column(default=0)
    stock: Mapped[int] = mapped_column(default=0)
    status: Mapped[str] = mapped_column(
        ShortText(16), default=ProductStatus.DRAFT.value, index=True
    )
    image_url: Mapped[str | None] = mapped_column(ShortText(255), nullable=True, default=None)

    __table_args__ = (
        # SKU 只在租户内唯一：A 租户的 SKU-1 不能挡住 B 租户
        UniqueConstraint("tenant_id", "sku", name="uq_product_tenant_sku"),
        Index("ix_product_tenant_status", "tenant_id", "status"),
        CheckConstraint("price_cents >= 0", name="price_non_negative"),
        CheckConstraint("stock >= 0", name="stock_non_negative"),
    )

    def __repr__(self) -> str:
        return f"<Product {self.sku} stock={self.stock}>"


__all__ = ["Product"]
