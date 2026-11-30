"""蓝图路由：项目级 → 应用级 → 接口级（三级管理）。

- 项目级（本文件）：`/api/v1` + 按 app 名挂载；
- 应用级（`<dir>/<app>/router.py`）：聚合该 app 的 `api/*.py`；
- 接口级（`<dir>/<app>/api/*.py`）：每个文件一个 `router`。

`swift-api startapp` 生成目录后会自动登记到 `APP_DIRS`，不需要手改本文件。
"""

from __future__ import annotations

import importlib
import pkgutil

from swiftapi.core.http import Router

API_PREFIX = "/api/v1"
APP_DIRS: tuple[str, ...] = ("apps",)


def load_app_routers() -> list[tuple[str, Router]]:
    """扫描 APP_DIRS 下每个包，取其中的 `router`。"""
    found: list[tuple[str, Router]] = []
    for directory in APP_DIRS:
        try:
            package = importlib.import_module(f"__PROJECT__.{directory}")
        except ModuleNotFoundError:
            continue
        for info in pkgutil.iter_modules(package.__path__):
            if info.name.startswith("_"):
                continue
            try:
                module = importlib.import_module(f"__PROJECT__.{directory}.{info.name}.router")
            except ModuleNotFoundError:
                continue
            router = getattr(module, "router", None)
            if isinstance(router, Router):
                found.append((info.name, router))
    return found


api_router = Router(prefix=API_PREFIX)
for _name, _router in load_app_routers():
    api_router.include_router(_router, prefix=f"/{_name}")

__all__ = ["API_PREFIX", "APP_DIRS", "api_router", "load_app_routers"]
