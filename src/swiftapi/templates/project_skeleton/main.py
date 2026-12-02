"""应用入口：装配 + 本地启动。

    python main.py --reload           # 开发（默认 8001）
    uvicorn --factory __PROJECT__.main:create_app

项目根目录就是包目录，父级才是导入根；直接 `python main.py` 时要先补 sys.path，
否则会报 `No module named '__PROJECT__'`。
"""

from __future__ import annotations

import sys
from pathlib import Path

if __package__ in {None, ""}:  # python main.py：把父目录加进导入路径
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from __PROJECT__ import models  # noqa: F401 - 导入即注册全部 ORM 模型
from __PROJECT__.apps.router import api_router
from __PROJECT__.endpoints import load_routers as load_endpoint_routers
from __PROJECT__.resources import load_routers as load_resource_routers

from swiftapi.app.factory import build_app
from swiftapi.config.settings import Settings, load_settings
from swiftapi.core.http import App

SETTINGS_MODULE = "__PROJECT__.core.settings"

# 导入即注册：资源/端点的 service 会 import 内核的 outbox 等模型，
# 放在模块级别保证"只要 import 了 main，metadata 就是完整的"（迁移与测试都依赖这点）。
EXTRA_ROUTERS = (*load_endpoint_routers(), *load_resource_routers())


def create_app(settings: Settings | None = None) -> App:
    """ASGI 工厂：`uvicorn --factory __PROJECT__.main:create_app`。"""
    resolved = settings or load_settings(SETTINGS_MODULE)
    app = build_app(resolved, include_builtin_modules=False)
    app.include_router(api_router)
    # `new endpoint` / `new resource` 生成的路由（各自带 prefix）
    for router in EXTRA_ROUTERS:
        app.include_router(router, prefix="/api/v1")
    return app


def main() -> None:
    import argparse

    import uvicorn

    from __PROJECT__.core.settings import settings

    parser = argparse.ArgumentParser(description="__PROJECT__ 本地启动")
    parser.add_argument("--host", default=settings["server"]["host"])
    parser.add_argument("--port", type=int, default=settings["server"]["port"])
    parser.add_argument("--reload", action="store_true")
    args = parser.parse_args()

    uvicorn.run(
        "__PROJECT__.main:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        reload=args.reload,
        # reload 会另起子进程：用 app_dir 保证子进程也能导入项目包
        app_dir=str(Path(__file__).resolve().parent.parent),
    )


if __name__ == "__main__":
    main()
