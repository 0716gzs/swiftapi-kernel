"""把内核装成一个真实服务：示例项目的装配入口。

    uvicorn --factory examples.helpdesk.app:create_app
"""

from __future__ import annotations

from examples.helpdesk import models  # noqa: F401 - 注册模型
from examples.helpdesk.api import router as tickets_router
from examples.helpdesk.endpoints import load_routers
from examples.helpdesk.events import register_consumer
from examples.helpdesk.models import Comment, Ticket
from examples.helpdesk.schemas import CommentUpdate, TicketCreate, TicketUpdate
from swiftapi.app.factory import build_app
from swiftapi.config.settings import Settings, load_settings
from swiftapi.core.admin.registry import AdminModel
from swiftapi.core.http import App
from swiftapi.core.security.principal import register_role

SETTINGS_MODULE = "examples.helpdesk.settings"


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
    for router in load_routers():
        app.include_router(router, prefix="/api/v1")

    # 事件消费者：Outbox → 中继 → 审计表
    register_consumer(app.state.bus, app.state.database.session_factory)

    # 管理后台：注册自己的模型
    if resolved.admin.enabled:
        # build_app 在 admin.enabled 时已挂好后台路由，这里只注册模型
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
        registry.register(
            AdminModel(
                slug="comments",
                model=Comment,
                form_schema=CommentUpdate,
                can_create=False,  # 评论由业务 API 写入，后台只做编辑
                list_fields=("id", "ticket_id", "body"),
                search_field="body",
            )
        )

    return app
