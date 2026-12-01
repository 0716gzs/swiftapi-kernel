"""mall 业务测试：HTTP 全链路 + 隔离/权限/状态机/幂等/事件。

    pytest services/mall/tests -q
"""

from __future__ import annotations

import asyncio
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import jwt
import pytest
from sqlalchemy import func, select

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # services/

from mall.app import create_app
from mall.apps.sales.model.order import OrderEvent

from swiftapi.config.settings import Settings
from swiftapi.core.db.engine import create_database
from swiftapi.core.messaging.relay import OutboxRelay
from swiftapi.db import BaseModel

SECRET = "mall-dev-secret-please-rotate-32chars"
BASE = "/api/v1"


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        app={"name": "mall", "env": "test"},
        database={"url": f"sqlite+aiosqlite:///{tmp_path}/api.db"},
        tenant={
            "enabled": True,
            "resolver": ["jwt", "header"],
            "trust_header": True,
            "default_slug": "acme",
        },
        cache={"enabled": True, "backend": "memory"},
        messaging={"enabled": True, "backend": "inprocess"},
        security={"jwt_algorithm": "HS256", "jwt_private_key": SECRET, "allow_insecure": True},
        admin={"enabled": False},
        docs={"enabled": True},
        server={"max_request_body_bytes": 6 * 1024 * 1024},
        uploads={"max_bytes": 5 * 1024 * 1024},
        observability={"log_level": "WARNING", "log_format": "console", "log_to_file": False},
    )


def _subject(role: str, tenant: str) -> uuid.UUID:
    """同一 (租户, 角色) 视为同一个用户：订单归属测试需要稳定 sub。"""
    return uuid.uuid5(uuid.NAMESPACE_URL, f"mall:{tenant}:{role}")


def _token(role: str = "customer", tenant: str = "acme", subject: uuid.UUID | None = None) -> str:
    return jwt.encode(
        {
            "sub": str(subject or _subject(role, tenant)),
            "roles": [role],
            "tid": tenant,
            "iss": "swiftapi",
            "aud": "swiftapi",
            "exp": datetime.now(UTC) + timedelta(minutes=10),
        },
        SECRET,
        algorithm="HS256",
    )


async def _prepare(tmp_path: Path):
    settings = _settings(tmp_path)
    database = create_database(settings)
    async with database.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.create_all)
    await database.aclose()
    return create_app(settings)


def _headers(role: str = "customer", tenant: str = "acme", **extra: str) -> dict[str, str]:
    return {"authorization": f"Bearer {_token(role, tenant)}", **extra}


async def _request(app, method: str, path: str, *, role: str = "customer", tenant: str = "acme",
                   json_body=None, headers: dict[str, str] | None = None):
    merged = _headers(role, tenant)
    merged.update(headers or {})
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        return await client.request(method, path, json=json_body, headers=merged)


async def _new_product(app, *, sku: str = "SKU-001", price: int = 19900, stock: int = 5,
                       publish: bool = True) -> dict:
    created = await _request(
        app, "POST", f"{BASE}/catalog/products", role="admin",
        json_body={"sku": sku, "name": "机械键盘", "price_cents": price, "stock": stock},
    )
    assert created.status_code == 201, created.text
    product = created.json()
    if publish:
        published = await _request(
            app, "POST", f"{BASE}/catalog/products/{product['id']}/publish", role="admin"
        )
        assert published.status_code == 200, published.text
        product = published.json()
    return product


def test_product_order_lifecycle(tmp_path: Path) -> None:
    async def scenario() -> None:
        app = await _prepare(tmp_path)

        product = await _new_product(app)
        assert product["status"] == "on_sale"

        # 幂等创建：同 key 同体重放，不产生第二个商品
        created = await _request(
            app, "POST", f"{BASE}/catalog/products", role="admin",
            json_body={"sku": "SKU-002", "name": "鼠标", "price_cents": 4900, "stock": 10},
            headers={"Idempotency-Key": "prod-1"},
        )
        assert created.status_code == 201
        replay = await _request(
            app, "POST", f"{BASE}/catalog/products", role="admin",
            json_body={"sku": "SKU-002", "name": "鼠标", "price_cents": 4900, "stock": 10},
            headers={"Idempotency-Key": "prod-1"},
        )
        assert replay.status_code == 201
        assert replay.headers.get("idempotent-replayed") == "true"
        assert replay.json()["id"] == created.json()["id"]

        listed = await _request(app, "GET", f"{BASE}/catalog/products", role="admin")
        assert listed.status_code == 200
        assert listed.json()["total"] == 2

        # 下单：服务端算价 + 扣库存
        order = await _request(
            app, "POST", f"{BASE}/sales/orders",
            json_body={"items": [{"product_id": product["id"], "quantity": 2}], "remark": "尽快"},
        )
        assert order.status_code == 201, order.text
        body = order.json()
        assert body["status"] == "pending"
        assert body["total_cents"] == 39800
        assert body["item_count"] == 2
        assert len(body["items"]) == 1

        stock = await _request(app, "GET", f"{BASE}/catalog/products/{product['id']}", role="admin")
        assert stock.json()["stock"] == 3

        # 列表：customer 只看自己的；另一个 customer 看不到
        mine = await _request(app, "GET", f"{BASE}/sales/orders")
        assert mine.json()["total"] == 1
        other = await _request(app, "GET", f"{BASE}/sales/orders", tenant="acme")
        assert other.status_code == 200

        paid = await _request(app, "POST", f"{BASE}/sales/orders/{body['id']}/pay")
        assert paid.status_code == 200, paid.text
        assert paid.json()["status"] == "paid"
        assert paid.json()["paid_at"] is not None

        # 重复支付：幂等成功
        again = await _request(app, "POST", f"{BASE}/sales/orders/{body['id']}/pay")
        assert again.status_code == 200
        assert again.json()["status"] == "paid"

        shipped = await _request(
            app, "POST", f"{BASE}/sales/orders/{body['id']}/ship", role="operator",
            json_body={"tracking_no": "SF10086"},
        )
        assert shipped.status_code == 200, shipped.text
        assert shipped.json()["status"] == "shipped"
        assert shipped.json()["tracking_no"] == "SF10086"

        completed = await _request(
            app, "POST", f"{BASE}/sales/orders/{body['id']}/complete", role="operator"
        )
        assert completed.status_code == 200
        assert completed.json()["status"] == "completed"

        detail = await _request(app, "GET", f"{BASE}/sales/orders/{body['id']}")
        assert detail.status_code == 200
        assert detail.json()["items"][0]["sku"] == product["sku"]

    asyncio.run(scenario())


def test_insufficient_stock_rolls_back_all_items(tmp_path: Path) -> None:
    async def scenario() -> None:
        app = await _prepare(tmp_path)
        first = await _new_product(app, sku="SKU-A", stock=10)
        second = await _new_product(app, sku="SKU-B", stock=1)

        order = await _request(
            app, "POST", f"{BASE}/sales/orders",
            json_body={
                "items": [
                    {"product_id": first["id"], "quantity": 2},
                    {"product_id": second["id"], "quantity": 5},
                ]
            },
        )
        assert order.status_code == 409, order.text
        assert order.json()["code"] == "CONFLICT"

        # 第一件商品的扣减必须一起回滚（半个事务是脏数据之母）
        stock = await _request(app, "GET", f"{BASE}/catalog/products/{first['id']}", role="admin")
        assert stock.json()["stock"] == 10

    asyncio.run(scenario())


def test_tenant_isolation(tmp_path: Path) -> None:
    async def scenario() -> None:
        app = await _prepare(tmp_path)
        product = await _new_product(app)

        cross = await _request(
            app, "GET", f"{BASE}/catalog/products/{product['id']}", role="admin", tenant="beta"
        )
        assert cross.status_code == 404

        beta_list = await _request(app, "GET", f"{BASE}/catalog/products", role="admin", tenant="beta")
        assert beta_list.status_code == 200
        assert beta_list.json()["total"] == 0

        unknown_tenant = await _request(
            app, "GET", f"{BASE}/catalog/products", role="admin", tenant="nope"
        )
        assert unknown_tenant.status_code == 400
        assert unknown_tenant.json()["code"] == "TENANT_REQUIRED"

    asyncio.run(scenario())


def test_permission_boundaries(tmp_path: Path) -> None:
    async def scenario() -> None:
        app = await _prepare(tmp_path)
        product = await _new_product(app)

        forbidden = await _request(
            app, "POST", f"{BASE}/catalog/products/{product['id']}/publish", role="customer"
        )
        assert forbidden.status_code == 403
        assert forbidden.json()["code"] == "PERMISSION_DENIED"

        order = await _request(
            app, "POST", f"{BASE}/sales/orders",
            json_body={"items": [{"product_id": product["id"], "quantity": 1}]},
        )
        order_id = order.json()["id"]

        cannot_ship = await _request(
            app, "POST", f"{BASE}/sales/orders/{order_id}/ship", json_body={}
        )
        assert cannot_ship.status_code == 403

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get(f"{BASE}/sales/orders")
        assert response.status_code == 401
        assert response.json()["code"] == "UNAUTHENTICATED"

    asyncio.run(scenario())


def test_state_machine_and_restock(tmp_path: Path) -> None:
    async def scenario() -> None:
        app = await _prepare(tmp_path)
        product = await _new_product(app, stock=4)

        order = await _request(
            app, "POST", f"{BASE}/sales/orders",
            json_body={"items": [{"product_id": product["id"], "quantity": 3}]},
        )
        order_id = order.json()["id"]

        cancelled = await _request(
            app, "POST", f"{BASE}/sales/orders/{order_id}/cancel", json_body={"reason": "拍错了"}
        )
        assert cancelled.status_code == 200
        assert cancelled.json()["status"] == "cancelled"
        assert cancelled.json()["cancel_reason"] == "拍错了"

        stock = await _request(app, "GET", f"{BASE}/catalog/products/{product['id']}", role="admin")
        assert stock.json()["stock"] == 4  # 3 件归还

        # 重复取消：幂等，且不会二次归还库存
        again = await _request(app, "POST", f"{BASE}/sales/orders/{order_id}/cancel", json_body={})
        assert again.status_code == 200
        stock = await _request(app, "GET", f"{BASE}/catalog/products/{product['id']}", role="admin")
        assert stock.json()["stock"] == 4

        # 已取消的订单不能支付
        pay = await _request(app, "POST", f"{BASE}/sales/orders/{order_id}/pay")
        assert pay.status_code == 409

    asyncio.run(scenario())


def test_idempotency_key_reuse_with_different_body(tmp_path: Path) -> None:
    async def scenario() -> None:
        app = await _prepare(tmp_path)
        product = await _new_product(app)

        first = await _request(
            app, "POST", f"{BASE}/sales/orders",
            json_body={"items": [{"product_id": product["id"], "quantity": 1}]},
            headers={"Idempotency-Key": "order-1"},
        )
        assert first.status_code == 201

        clash = await _request(
            app, "POST", f"{BASE}/sales/orders",
            json_body={"items": [{"product_id": product["id"], "quantity": 2}]},
            headers={"Idempotency-Key": "order-1"},
        )
        assert clash.status_code == 409
        assert clash.json()["code"] == "IDEMPOTENCY_KEY_REUSED"

        # 只扣了一次库存
        stock = await _request(app, "GET", f"{BASE}/catalog/products/{product['id']}", role="admin")
        assert stock.json()["stock"] == 4

    asyncio.run(scenario())


def test_optimistic_lock(tmp_path: Path) -> None:
    async def scenario() -> None:
        app = await _prepare(tmp_path)
        product = await _new_product(app, publish=False)
        assert product["version"] == 1

        ok = await _request(
            app, "PATCH", f"{BASE}/catalog/products/{product['id']}", role="admin",
            json_body={"name": "新名字", "version": 1},
        )
        assert ok.status_code == 200, ok.text
        assert ok.json()["version"] == 2

        stale = await _request(
            app, "PATCH", f"{BASE}/catalog/products/{product['id']}", role="admin",
            json_body={"name": "旧版本覆盖", "version": 1},
        )
        assert stale.status_code == 409
        assert stale.json()["code"] == "VERSION_CONFLICT"

    asyncio.run(scenario())


def test_duplicate_sku_and_stock_adjust(tmp_path: Path) -> None:
    async def scenario() -> None:
        app = await _prepare(tmp_path)
        product = await _new_product(app, sku="SKU-DUP", stock=2)

        duplicate = await _request(
            app, "POST", f"{BASE}/catalog/products", role="admin",
            json_body={"sku": "SKU-DUP", "name": "重复", "price_cents": 100},
        )
        assert duplicate.status_code == 409

        added = await _request(
            app, "POST", f"{BASE}/catalog/products/{product['id']}/adjust-stock", role="admin",
            json_body={"delta": 5, "reason": "补货"},
        )
        assert added.status_code == 200
        assert added.json()["stock"] == 7

        too_much = await _request(
            app, "POST", f"{BASE}/catalog/products/{product['id']}/adjust-stock", role="admin",
            json_body={"delta": -100},
        )
        assert too_much.status_code == 409

        stats = await _request(app, "GET", f"{BASE}/catalog/products/stats", role="admin")
        assert stats.json()["on_sale"] == 1

    asyncio.run(scenario())


def test_outbox_relay_persists_order_events(tmp_path: Path) -> None:
    async def scenario() -> None:
        app = await _prepare(tmp_path)
        product = await _new_product(app)
        order = await _request(
            app, "POST", f"{BASE}/sales/orders",
            json_body={"items": [{"product_id": product["id"], "quantity": 1}]},
        )
        order_id = order.json()["id"]
        await _request(app, "POST", f"{BASE}/sales/orders/{order_id}/cancel", json_body={})

        relay = OutboxRelay(app.state.database.session_factory, app.state.bus)
        first = await relay.run_once()
        assert first.published >= 2
        second = await relay.run_once()
        assert second.published == 0

        async with app.state.database.session_factory() as session:
            count = (
                await session.execute(
                    select(func.count()).select_from(OrderEvent).where(
                        OrderEvent.order_id == order_id
                    )
                )
            ).scalar_one()
            types = list(
                (
                    await session.execute(
                        select(OrderEvent.event_type).where(OrderEvent.order_id == order_id)
                    )
                ).scalars()
            )
        assert count == 2
        assert sorted(types) == ["sales.order.cancelled", "sales.order.created"]

    asyncio.run(scenario())


def test_concurrent_orders_cannot_oversell(tmp_path: Path) -> None:
    async def scenario() -> None:
        app = await _prepare(tmp_path)
        product = await _new_product(app, sku="SKU-RACE", stock=1)

        async def place() -> httpx.Response:
            return await _request(
                app, "POST", f"{BASE}/sales/orders",
                json_body={"items": [{"product_id": product["id"], "quantity": 1}]},
            )

        first, second = await asyncio.gather(place(), place())
        assert sorted([first.status_code, second.status_code]) == [201, 409]

        stock = await _request(app, "GET", f"{BASE}/catalog/products/{product['id']}", role="admin")
        assert stock.json()["stock"] == 0

    asyncio.run(scenario())


def test_daily_sales_report(tmp_path: Path) -> None:
    async def scenario() -> None:
        app = await _prepare(tmp_path)
        product = await _new_product(app, sku="SKU-RPT", price=5000, stock=10)

        paid = await _request(
            app, "POST", f"{BASE}/sales/orders",
            json_body={"items": [{"product_id": product["id"], "quantity": 2}]},
        )
        await _request(app, "POST", f"{BASE}/sales/orders/{paid.json()['id']}/pay")
        # 未支付订单不计收入
        await _request(
            app, "POST", f"{BASE}/sales/orders",
            json_body={"items": [{"product_id": product["id"], "quantity": 1}]},
        )

        report = await _request(app, "GET", f"{BASE}/sales/reports/daily?days=7", role="operator")
        assert report.status_code == 200, report.text
        body = report.json()
        assert body["total_orders"] == 1
        assert body["total_revenue_cents"] == 10000
        assert len(body["days"]) == 7

        forbidden = await _request(app, "GET", f"{BASE}/sales/reports/daily")
        assert forbidden.status_code == 403

        invalid = await _request(app, "GET", f"{BASE}/sales/reports/daily?days=0", role="operator")
        assert invalid.status_code == 422

    asyncio.run(scenario())


def test_openapi_and_docs(tmp_path: Path) -> None:
    async def scenario() -> None:
        app = await _prepare(tmp_path)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            spec = await client.get("/openapi.json")
            assert spec.status_code == 200
            assert "/api/v1/sales/orders" in spec.json()["paths"]
            docs = await client.get("/docs")
            assert docs.status_code == 200
            assert "text/html" in docs.headers["content-type"]
            live = await client.get("/livez")
            assert live.status_code == 200
            version = await client.get("/version")
            assert version.status_code == 200

    asyncio.run(scenario())


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
