"""项目级路由：`/api/v1` + 按 app 名挂载（三级路由的第一级）。

    /api/v1/admin/users     ← apps/admin/api/user.py
    /api/v1/<app>/...       ← apps/<app>/router.py

扫描 `apps/*/router.py`，新增 app 不需要改本文件。
"""

from __future__ import annotations

import importlib
import pkgutil

from swiftapi.core.http import Router

API_PREFIX = "/api/v1"

api_router = Router(prefix=API_PREFIX)

# 本模块是 apps/router.py，`__name__` 去掉最后一段就是 apps 包
APPS_PACKAGE = __name__.rsplit(".", 1)[0]


def load_app_routers() -> list[tuple[str, Router]]:
    """返回 [(app 名, 该 app 的路由)]；没有 router.py 的子包自动跳过。"""
    package = importlib.import_module(APPS_PACKAGE)
    found: list[tuple[str, Router]] = []
    for info in pkgutil.iter_modules(package.__path__):
        if info.name.startswith("_"):
            continue
        try:
            module = importlib.import_module(f"{APPS_PACKAGE}.{info.name}.router")
        except ModuleNotFoundError:
            continue
        router = getattr(module, "router", None)
        if isinstance(router, Router):
            found.append((info.name, router))
    return found


for _app_name, _app_router in load_app_routers():
    api_router.include_router(_app_router, prefix=f"/{_app_name}")

__all__ = ["API_PREFIX", "api_router", "load_app_routers"]
