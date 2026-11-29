"""DI 容器的启动期校验与作用域行为（架构文档 §11.2）。"""

from __future__ import annotations

from typing import Any

import pytest

from swiftapi.core.container import Container, ContainerError, Provider, RequestScope, Scope


async def _constant(**_: Any) -> str:
    return "value"


def _container_with_chain() -> Container:
    container = Container()
    container.register_value("settings", {"env": "test"})

    async def make_session(settings: dict[str, str]) -> dict[str, str]:
        return {"session": settings["env"]}

    async def make_service(session: dict[str, str]) -> dict[str, str]:
        return {"service": session["session"]}

    container.register(
        Provider("session", make_session, Scope.REQUEST, ("settings",))
    )
    container.register(
        Provider("service", make_service, Scope.REQUEST, ("session",))
    )
    return container


async def test_singleton_created_once() -> None:
    container = Container()
    calls: list[int] = []

    async def factory() -> object:
        calls.append(1)
        return object()

    container.register(Provider("obj", factory, Scope.SINGLETON))
    container.seal()
    scope = RequestScope()
    first = await container.resolve("obj", scope)
    second = await container.resolve("obj", scope)
    assert first is second
    assert len(calls) == 1


async def test_request_scope_is_per_request() -> None:
    container = _container_with_chain()
    container.seal()
    left, right = RequestScope(), RequestScope()
    assert await container.resolve("service", left) == {"service": "test"}
    assert (await container.resolve("session", left)) is (await container.resolve("session", left))
    assert (await container.resolve("session", left)) is not (
        await container.resolve("session", right)
    )


def test_missing_provider_reports_dependent() -> None:
    container = Container()
    container.register(Provider("service", _constant, Scope.SINGLETON, ("cache",)))
    with pytest.raises(ContainerError) as exc:
        container.seal()
    assert '缺失 provider: "cache"' in str(exc.value)
    assert '"service"' in str(exc.value)


def test_cycle_detected() -> None:
    container = Container()
    container.register(Provider("a", _constant, Scope.SINGLETON, ("b",)))
    container.register(Provider("b", _constant, Scope.SINGLETON, ("a",)))
    with pytest.raises(ContainerError) as exc:
        container.seal()
    assert "循环依赖" in str(exc.value)
    assert "a → b → a" in str(exc.value)


def test_scope_inversion_detected() -> None:
    container = Container()
    container.register(Provider("session", _constant, Scope.REQUEST))
    container.register(Provider("cache", _constant, Scope.SINGLETON, ("session",)))
    with pytest.raises(ContainerError) as exc:
        container.seal()
    assert "作用域倒挂" in str(exc.value)
    assert "request 级" in str(exc.value)


def test_duplicate_registration_rejected() -> None:
    container = Container()
    container.register(Provider("a", _constant, Scope.SINGLETON))
    with pytest.raises(ContainerError):
        container.register(Provider("a", _constant, Scope.SINGLETON))


def test_cannot_register_after_seal() -> None:
    container = Container()
    container.register(Provider("a", _constant, Scope.SINGLETON))
    container.seal()
    with pytest.raises(ContainerError) as exc:
        container.register(Provider("b", _constant, Scope.SINGLETON))
    assert "已冻结" in str(exc.value)


async def test_override_is_scoped() -> None:
    container = Container()
    container.register(Provider("dep", _constant, Scope.TRANSIENT))
    container.seal()

    async def fake() -> str:
        return "fake"

    with container.override("dep", fake):
        assert await container.resolve("dep", RequestScope()) == "fake"
    assert await container.resolve("dep", RequestScope()) == "value"


async def test_aclose_closes_singletons() -> None:
    closed: list[str] = []

    class Resource:
        async def aclose(self) -> None:
            closed.append("closed")

    container = Container()

    async def factory() -> Resource:
        return Resource()

    container.register(Provider("res", factory, Scope.SINGLETON))
    container.seal()
    await container.resolve("res", RequestScope())
    await container.aclose()
    assert closed == ["closed"]
