"""装配入口：把内核装成 mall 服务。

    uvicorn --factory mall.app:create_app
    python start.py --reload

这是唯一允许有"接线副作用"的文件：注册角色、挂路由、注册后台模型、订阅事件。
"""

from __future__ import annotations

from mall import models  # noqa: F401 - 导入即注册全部 ORM 模型
from mall.apps.catalog.model.product import Product
from mall.apps.catalog.schema.product import ProductAdminUpdate, ProductCreate
from mall.apps.sales.model.order import Order, OrderEvent, OrderItem
from mall.apps.sales.schema.order import OrderAdminUpdate
from mall.events import register_consumer
from mall.router import api_router
from swiftapi.app.factory import build_app
from swiftapi.config.settings import Settings, load_settings
from swiftapi.core.admin.registry import AdminModel
from swiftapi.core.http import App
from swiftapi.core.security.principal import register_role

SETTINGS_MODULE = "mall.conf.settings"

#: 开发期的租户目录（生产由平台租户表/注册中心提供）
DEV_TENANTS: tuple[str, ...] = ("acme", "beta")


def _register_roles() -> None:
    """角色 → 权限。内核只内置 admin/member；业务角色在应用启动时注册。"""
    admin_permissions = frozenset(
        {
            "catalog:read",
            "catalog:write",
            "sales:read",
            "sales:write",
            "sales:manage",
            # 后台自身的权限，缺了会导致 /admin 403
            "admin:view",
            "admin:create",
            "admin:edit",
            "admin:export",
            "admin:manage",
        }
    )
    register_role("admin", admin_permissions)
    register_role("operator", admin_permissions - {"admin:edit", "admin:manage", "admin:export"})
    register_role("viewer", frozenset({"catalog:read", "sales:read", "admin:view"}))
    register_role("customer", frozenset({"catalog:read", "sales:read", "sales:write"}))


def _register_admin_models(app: App) -> None:
    registry = app.state.admin_registry
    registry.register(
        AdminModel(
            slug="products",
            model=Product,
            form_schema=ProductAdminUpdate,
            create_schema=ProductCreate,
            list_fields=("id", "sku", "name", "price_cents", "stock", "status"),
            search_field="name",
            title="商品",
        )
    )
    registry.register(
        AdminModel(
            slug="orders",
            model=Order,
            form_schema=OrderAdminUpdate,
            can_create=False,  # 订单必须走业务下单接口（价格/库存/订单号由服务端生成）
            list_fields=(
                "id",
                "order_no",
                "customer_id",
                "status",
                "total_cents",
                "tracking_no",
                "created_at",
            ),
            search_field="order_no",
            title="订单",
        )
    )
    registry.register(
        AdminModel(
            slug="order-items",
            model=OrderItem,
            form_schema=None,  # 明细只读：改数量会破坏金额一致性
            list_fields=("id", "order_id", "sku", "quantity", "subtotal_cents"),
            search_field="sku",
            can_edit=False,
            title="订单明细",
        )
    )
    registry.register(
        AdminModel(
            slug="order-events",
            model=OrderEvent,
            form_schema=None,
            list_fields=("id", "event_type", "order_id", "created_at"),
            search_field="event_type",
            can_edit=False,
            title="订单事件",
        )
    )


def create_app(settings: Settings | None = None) -> App:
    _register_roles()
    resolved = settings or load_settings(SETTINGS_MODULE)
    app = build_app(
        resolved,
        include_builtin_modules=False,  # 不加载内核示例 users 模块
        extra_routers=(),
    )
    app.include_router(api_router)

    # 租户目录：静态注册，未知租户按 404 处理（不自动建租户）
    for slug in DEV_TENANTS:
        app.state.tenant_catalog.register(slug)

    # Outbox → 中继（lifespan）→ 消费落流水
    register_consumer(app.state.bus, app.state.database.session_factory)

    if resolved.admin.enabled:
        _register_admin_models(app)

    return app
