"""项目应用定位：CLI 的 run / openapi 都要找"用户的应用"，不是内核默认应用。

生成的项目结构是 `<parent>/<package>/app.py`，包目录的父级才是导入根；
`discover_settings_module()` 已经能定位项目根，这里复用它并把父级补进 sys.path。
"""

from __future__ import annotations

import importlib
import inspect
import sys
from collections.abc import Callable
from typing import Any, cast

from swiftapi.config.settings import discover_settings_module

KERNEL_APP = "swiftapi.app.factory:create_app"


def discover_app_reference(explicit: str | None = None) -> str:
    """返回 `模块:工厂`；显式优先，其次项目 `<包名>.app:create_app`，最后内核默认。"""
    if explicit:
        return explicit
    found = discover_settings_module()
    if found is None:
        return KERNEL_APP
    _, root = found
    parent = str(root.parent)
    if parent not in sys.path:
        sys.path.insert(0, parent)
    # 只判断文件，不 import：发现阶段不产生副作用，也不会命中 sys.modules 里的
    # 同名旧包（测试里同一个 tmp 包名会缓存）。真正的导入交给调用方。
    # 新布局工厂在 main.py；0.1.x 布局在 app.py。
    for entry in ("app.py", "main.py"):
        if (root / entry).is_file():
            module = entry[: -len(".py")]
            return f"{root.name}.{module}:create_app"
    return KERNEL_APP


def call_factory(factory: Callable[..., Any], settings: Any) -> Any:
    """兼容 `create_app(settings)` 与 `create_app()` 两种签名。"""
    if inspect.signature(factory).parameters:
        return factory(settings)
    return factory()


def import_factory(reference: str) -> Callable[..., Any]:
    module_path, _, attribute = reference.partition(":")
    module = importlib.import_module(module_path)
    factory = getattr(module, attribute or "create_app", None)
    if not callable(factory):
        raise AttributeError(f"{reference!r} 不是可调用的应用工厂")
    return cast(Callable[..., Any], factory)
