"""接口层：一个文件一个资源，模块级 `router` 会被自动装配。

`swiftapi new endpoint --app __APP__` / `new resource --app __APP__` 生成的
文件落在这里即可，不需要改任何注册代码。
"""

from __future__ import annotations

import importlib
import pkgutil

from swiftapi.core.http import Router


def load_routers() -> list[Router]:
    routers: list[Router] = []
    for info in pkgutil.iter_modules(__path__):
        if info.name.startswith("_"):
            continue
        module = importlib.import_module(f"{__name__}.{info.name}")
        router = getattr(module, "router", None)
        if isinstance(router, Router):
            routers.append(router)
    return routers


__all__ = ["load_routers"]
