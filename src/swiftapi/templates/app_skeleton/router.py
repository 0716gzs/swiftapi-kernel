"""应用级路由：聚合本 app 的 `api/*.py`（接口级）。

项目级 `__PROJECT__/router.py` 会自动把它挂到 `/api/v1/__APP__`。
"""

from __future__ import annotations

from swiftapi.core.http import Router

from __PROJECT__.__APPS_DIR__.__APP__.api import load_routers

router = Router(tags=("__APP__",))
for _router in load_routers():
    router.include_router(_router)

__all__ = ["router"]
