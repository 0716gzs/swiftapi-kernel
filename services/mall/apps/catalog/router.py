"""应用级路由：聚合本 app 的 `api/*.py`（接口级）。

项目级 `mall/router.py` 会自动把它挂到 `/api/v1/catalog`。
"""

from __future__ import annotations

from mall.apps.catalog.api import load_routers
from swiftapi.core.http import Router

router = Router(tags=("catalog",))
for _router in load_routers():
    router.include_router(_router)

__all__ = ["router"]
