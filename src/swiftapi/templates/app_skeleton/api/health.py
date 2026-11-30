"""健康检查示例：确认路由链路通了就可以删掉或改造。"""

from __future__ import annotations

from swiftapi.core.http import Router

router = Router()


@router.get("/ping", summary="__APP__ 存活检查")
async def ping() -> dict[str, str]:
    return {"app": "__APP__", "status": "ok"}
