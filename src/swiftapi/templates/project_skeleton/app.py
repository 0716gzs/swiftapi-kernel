"""ASGI 入口：引入 conf 中的配置并装配应用。

    uvicorn --factory __PROJECT__.app:create_app
"""

from __future__ import annotations

from __PROJECT__ import models  # noqa: F401 - 导入即注册全部 ORM 模型
from swiftapi.app.factory import build_app
from swiftapi.config.settings import Settings, load_settings
from swiftapi.core.http import App

from __PROJECT__.router import api_router

SETTINGS_MODULE = "__PROJECT__.conf.settings"


def create_app(settings: Settings | None = None) -> App:
    resolved = settings or load_settings(SETTINGS_MODULE)
    app = build_app(
        resolved,
        include_builtin_modules=False,  # 项目自己的业务走 apps/
        extra_routers=(),
    )
    app.include_router(api_router)
    return app
