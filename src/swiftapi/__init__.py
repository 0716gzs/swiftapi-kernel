"""SwiftAPI：异步微服务工程内核。

公共入口只有两处：
- `create_app`：构建 ASGI 应用；
- `swiftapi.db`：模型基类（`BaseModel` / `TenantScopedModel`）。
"""

from __future__ import annotations

from swiftapi.app.factory import build_app, create_app
from swiftapi.config.settings import Settings, load_settings
from swiftapi.version import __version__

__all__ = ["Settings", "__version__", "build_app", "create_app", "load_settings"]
