"""模型注册入口：迁移只扫"已经被 import 过"的模型。

新增 app 后在这里加一行导入，否则 `swiftapi db revision` 会少建表。

    swiftapi db revision --models __PROJECT__.models -m "add model" --dir migrations
"""

from __future__ import annotations

from __PROJECT__.apps.admin.model.user import User

__all__ = ["User"]

# 加载 resources/*/model.py 里注册的模型（new resource 生成的资源）
from __PROJECT__.resources import load_models as _load_resource_models  # noqa: E402

_load_resource_models()
