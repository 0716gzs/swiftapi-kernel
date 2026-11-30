"""资源包：`swiftapi new resource` 生成的 CRUD 竖切都在这里。

一个资源 = 一个目录：model / schemas / service / router / test_api。
框架不做自动扫描，这里只扫描**本项目**的 resources 目录。
"""

from __future__ import annotations

import importlib
import pkgutil

from swiftapi.core.http import Router


def _submodules() -> list[str]:
    return [f"{__name__}.{info.name}" for info in pkgutil.iter_modules(__path__)]


def load_models() -> None:
    """导入所有资源的 model 模块（让模型注册进 metadata，迁移才能看到）。"""
    for package in _submodules():
        importlib.import_module(f"{package}.model")


def load_routers() -> list[Router]:
    routers: list[Router] = []
    for package in _submodules():
        module = importlib.import_module(f"{package}.router")
        router = getattr(module, "router", None)
        if isinstance(router, Router):
            routers.append(router)
    return routers


__all__ = ["load_models", "load_routers"]
