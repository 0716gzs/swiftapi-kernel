"""模型层：`swiftapi.db` 的 `BaseModel` / `TenantScopedModel` 子类。

新模型记得在项目根的 `models.py` 里 import（startapp 已自动登记首个模型），
否则迁移扫不到。
"""

from __future__ import annotations

from __PROJECT__.apps.__APP__.model.__ENTITY__ import __ENTITY_CLASS__

__all__ = ["__ENTITY_CLASS__"]
