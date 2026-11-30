"""项目自有端点包：`swiftapi new endpoint` 会把新文件写在这里。

`load_routers()` 只扫描**本项目**的 endpoints 目录（框架本身不做自动发现），
这样新增接口不需要改 `app.py`。
"""

from __future__ import annotations

import importlib
import pkgutil

from swiftapi.core.http import Router


def load_routers() -> list[Router]:
    routers: list[Router] = []
    for info in pkgutil.iter_modules(__path__):
        module = importlib.import_module(f"{__name__}.{info.name}")
        router = getattr(module, "router", None)
        if isinstance(router, Router):
            routers.append(router)
    return routers


__all__ = ["load_routers"]
