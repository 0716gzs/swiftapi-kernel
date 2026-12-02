"""应用级路由：聚合本 app 的接口（接口级）。

项目级 `apps/router.py` 会自动把它挂到 `/api/v1/__APP__`。
新增接口文件放 `api/` 下即可，`load_routers()` 自动发现。
"""

from __future__ import annotations

from swiftapi.core.http import Router

from __PROJECT__.apps.__APP__.api import load_routers

router = Router(tags=("__APP__",))
for _router in load_routers():
    router.include_router(_router)

__all__ = ["router"]
