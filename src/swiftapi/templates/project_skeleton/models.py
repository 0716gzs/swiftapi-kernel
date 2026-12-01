"""领域模型入口：新增模型后在这里导入（迁移只扫已导入的模型）。

    swiftapi db revision --models __PROJECT__.models -m "add model" --dir migrations

为什么需要这个文件：SQLAlchemy 的 metadata 只包含"已经被 import 过"的模型。
忘记导入不会报错，只会少建一张表——这是最难排查的一类事故。
"""

from __future__ import annotations

# 新增模型后在这里加一行，例如：
# from __PROJECT__.apps.orders.model.order import Order  # noqa: F401
