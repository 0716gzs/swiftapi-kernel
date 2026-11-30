"""SwiftAPI：异步微服务工程内核。

包导入保持**零副作用**：`import swiftapi` 不会顺带加载路由、模型或数据库驱动。
需要 `create_app` / `build_app` 时按需解析（PEP 562 延迟导入）。
"""

from __future__ import annotations

from typing import Any

from swiftapi.config.settings import Settings, load_settings
from swiftapi.version import __version__

__all__ = ["Settings", "__version__", "build_app", "create_app", "load_settings"]


def __getattr__(name: str) -> Any:
    if name in {"build_app", "create_app"}:
        from swiftapi.app import factory

        return getattr(factory, name)
    raise AttributeError(f"module 'swiftapi' has no attribute {name!r}")
