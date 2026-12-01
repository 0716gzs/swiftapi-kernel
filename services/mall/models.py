"""领域模型入口：迁移与容器只认这一个模块。

新增 app 时在这里加一行 import（Django 的 `models.py` 同理）；
`swiftapi db revision --models mall.models` 就能扫到全部表。
"""

from __future__ import annotations

from mall.apps.catalog.model.product import Product
from mall.apps.sales.model.order import Order, OrderEvent, OrderItem

__all__ = ["Order", "OrderEvent", "OrderItem", "Product"]
