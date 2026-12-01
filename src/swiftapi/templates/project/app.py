"""把内核装成一个真实服务：示例项目的装配入口。

    uvicorn --factory __PROJECT__.app:create_app
"""

from __future__ import annotations

from __PROJECT__ import models  # noqa: F401 - 注册模型
from __PROJECT__.api import router as tickets_router
from __PROJECT__.endpoints import load_routers
from __PROJECT__.events import register_consumer
from __PROJECT__.models import Ticket
from __PROJECT__.resources import load_routers as load_resource_routers
from __PROJECT__.schemas import TicketCreate, TicketUpdate

from swiftapi.app.factory import build_app
from swiftapi.config.settings import Settings, load_settings
from swiftapi.core.admin.registry import AdminModel
from swiftapi.core.http import App
from swiftapi.core.security.principal import register_role

SETTINGS_MODULE = "__PROJECT__.settings"


def create_app(settings: Settings | None = None) -> App:
    register_role("agent", frozenset({"helpdesk:read", "helpdesk:write", "helpdesk:comment"}))
    register_role("customer", frozenset({"helpdesk:read", "helpdesk:comment"}))

    resolved = settings or load_settings(SETTINGS_MODULE)
    app = build_app(
        resolved,
        include_builtin_modules=False,
        extra_routers=(tickets_router,),
    )

    # 项目自有端点（`swiftapi new endpoint` 生成的都在这里）
    for router in (*load_routers(), *load_resource_routers()):
        app.include_router(router, prefix="/api/v1")

    # 事件消费者：Outbox → 中继 → 审计表
    register_consumer(app.state.bus, app.state.database.session_factory)

    # 管理后台：build_app 已挂好路由（admin.enabled），这里只注册模型
    if resolved.admin.enabled:
        registry = app.state.admin_registry
        registry.register(
            AdminModel(
                slug="tickets",
                model=Ticket,
                form_schema=TicketUpdate,
                create_schema=TicketCreate,
                list_fields=("id", "subject", "status", "priority"),
                search_field="subject",
            )
        )

    return app
