"""应用级路由：聚合 `api/` 下所有接口，由 `apps/router.py` 挂到 `/api/v1/admin`。"""

from __future__ import annotations

from swiftapi.core.http import Router

from __PROJECT__.apps.admin.api import load_routers

router = Router(tags=("admin",))
for _router in load_routers():
    router.include_router(_router)

__all__ = ["router"]
