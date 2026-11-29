"""DI 收敛验证：Container 管理请求作用域，Depends 从容器取（评审 P0-1）。"""

from __future__ import annotations

import asyncio

import httpx

from swiftapi.core.container import Container, Provider, RequestScope, Scope
from swiftapi.core.errors.handlers import register_exception_handlers
from swiftapi.core.http import App, Depends

CLOSED: list[str] = []


class RequestService:
    def __init__(self, request_id: str) -> None:
        self.request_id = request_id

    async def aclose(self) -> None:
        CLOSED.append(self.request_id)


def _app(container: Container, *, timeout_s: float = 5.0) -> App:
    app = App(
        title="di",
        version="0",
        openapi_url="",
        container=container,
        request_timeout_s=timeout_s,
    )
    register_exception_handlers(app)

    @app.get("/whoami")
    async def whoami(svc: RequestService = Depends("request_service")) -> dict[str, str]:
        return {"id": svc.request_id}

    return app


def _container() -> Container:
    container = Container()
    counter = {"n": 0}

    async def make_service() -> RequestService:
        counter["n"] += 1
        return RequestService(f"svc-{counter['n']}")

    container.register(Provider("request_service", make_service, Scope.REQUEST))
    return container


async def test_request_scope_per_request_and_closed() -> None:
    CLOSED.clear()
    app = _app(_container())
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        first = (await client.get("/whoami")).json()["id"]
        second = (await client.get("/whoami")).json()["id"]
    assert first != second, "请求作用域应为每个请求新建实例"
    assert [first, second] == CLOSED, "请求结束必须调用 aclose"


async def test_missing_provider_surfaces_as_500() -> None:
    app = _app(Container())
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/whoami")
    assert response.status_code == 500
    assert response.json()["code"] == "INTERNAL_ERROR"


async def test_container_validates_at_startup() -> None:
    container = Container()
    container.register(Provider("a", lambda: None, Scope.SINGLETON, ("missing",)))  # type: ignore[arg-type,return-value]
    try:
        container.seal()
    except Exception as exc:
        assert "缺失 provider" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("缺少依赖时 seal 必须失败")


async def test_request_timeout_returns_504() -> None:
    app = App(title="slow", version="0", openapi_url="", request_timeout_s=0.05)
    register_exception_handlers(app)

    @app.get("/slow")
    async def slow() -> dict[str, str]:
        await asyncio.sleep(0.2)
        return {}

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/slow")
    assert response.status_code == 504
    assert response.json()["code"] == "TIMEOUT"


async def test_draining_returns_503() -> None:
    app = _app(_container())
    app.begin_drain()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/whoami")
    assert response.status_code == 503
    assert response.json()["code"] == "SERVICE_DRAINING"


async def test_wait_idle_returns_quickly_when_idle() -> None:
    app = App(title="idle", version="0", openapi_url="")
    assert await app.wait_idle(0.1) is True
    assert app.active_requests == 0


async def test_request_scope_reused_for_same_key() -> None:
    container = _container()
    scope = RequestScope()
    container.seal()
    first = await container.resolve("request_service", scope)
    second = await container.resolve("request_service", scope)
    assert first is second
    await scope.close()
    assert CLOSED
