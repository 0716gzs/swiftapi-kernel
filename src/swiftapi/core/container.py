"""显式依赖注入容器（架构文档 §11.2）。

核心保证：**依赖图在启动期校验**——缺 provider、循环依赖、作用域倒挂
都会让进程直接拒绝启动，而不是等到第一次请求才炸。
"""

from __future__ import annotations

import contextlib
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

Factory = Callable[..., Awaitable[Any]]
Closer = Callable[[], Awaitable[None]]


class Scope(StrEnum):
    """对象生命周期。"""

    SINGLETON = "singleton"  # 进程级，禁止持有请求态
    REQUEST = "request"  # 一次请求一个实例
    TRANSIENT = "transient"  # 每次解析都新建


class ContainerError(RuntimeError):
    """依赖图非法（缺失 / 环 / 作用域倒挂 / 重复注册 / 冻结后注册）。"""


@dataclass(frozen=True, slots=True)
class Provider:
    key: str
    factory: Factory
    scope: Scope = Scope.SINGLETON
    deps: tuple[str, ...] = ()


@dataclass
class RequestScope:
    """请求作用域：缓存 + 关闭钩子，由 lifespan/依赖结束时回收。"""

    cache: dict[str, Any] = field(default_factory=dict)
    closers: list[Closer] = field(default_factory=list)

    def add_closer(self, closer: Closer) -> None:
        self.closers.append(closer)

    async def close(self) -> None:
        while self.closers:
            closer = self.closers.pop()
            with contextlib.suppress(Exception):  # 关闭失败不应影响其他资源
                await closer()
        self.cache.clear()


class Container:
    """注册 → 校验 → 解析。校验之后图冻结（seal），运行期不可再改。"""

    def __init__(self) -> None:
        self._providers: dict[str, Provider] = {}
        self._instances: dict[str, Any] = {}
        self._sealed = False
        self._singleton_closers: list[Closer] = []

    # ---------------- 注册 ----------------

    def register(self, provider: Provider) -> None:
        if self._sealed:
            raise ContainerError(f'容器已冻结，无法注册 "{provider.key}"')
        if provider.key in self._providers:
            raise ContainerError(f'provider 重复注册: "{provider.key}"')
        self._providers[provider.key] = provider

    def register_value(self, key: str, value: Any) -> None:
        async def _factory() -> Any:
            return value

        self.register(Provider(key=key, factory=_factory, scope=Scope.SINGLETON))

    @contextlib.contextmanager
    def override(self, key: str, factory: Factory) -> Iterator[None]:
        """测试替换：退出上下文即还原（不改变已构建的实例缓存）。"""
        previous = self._providers.get(key)
        was_sealed = self._sealed
        self._sealed = False
        self._providers[key] = Provider(key=key, factory=factory, scope=Scope.TRANSIENT)
        try:
            yield
        finally:
            if previous is not None:
                self._providers[key] = previous
            else:
                self._providers.pop(key, None)
            self._sealed = was_sealed

    # ---------------- 查询 ----------------

    def __contains__(self, key: str) -> bool:
        return key in self._providers

    @property
    def keys(self) -> tuple[str, ...]:
        return tuple(self._providers)

    def provider(self, key: str) -> Provider:
        try:
            return self._providers[key]
        except KeyError as exc:
            raise ContainerError(f'未注册的 provider: "{key}"') from exc

    # ---------------- 校验 ----------------

    def seal(self) -> None:
        """校验并冻结依赖图。启动期调用，失败即拒绝启动。"""
        self.validate()
        self._sealed = True

    def validate(self) -> None:
        self._check_missing()
        self._check_cycles()
        self._check_scope_inversion()

    def _check_missing(self) -> None:
        problems: list[str] = []
        for key, provider in self._providers.items():
            for dep in provider.deps:
                if dep not in self._providers:
                    problems.append(f'  ✗ 缺失 provider: "{dep}"（被 "{key}" 依赖）')
        if problems:
            raise ContainerError("依赖图不完整：\n" + "\n".join(sorted(problems)))

    def _check_cycles(self) -> None:
        visiting: set[str] = set()
        done: set[str] = set()
        stack: list[str] = []

        def walk(key: str) -> None:
            if key in done:
                return
            if key in visiting:
                cycle = [*stack[stack.index(key) :], key]
                raise ContainerError("检测到循环依赖：\n  " + " → ".join(cycle))
            visiting.add(key)
            stack.append(key)
            for dep in self._providers[key].deps:
                if dep in self._providers:
                    walk(dep)
            stack.pop()
            visiting.discard(key)
            done.add(key)

        for key in self._providers:
            walk(key)

    def _check_scope_inversion(self) -> None:
        problems: list[str] = []

        def walk(key: str, path: list[str]) -> None:
            provider = self._providers[key]
            for dep in provider.deps:
                if dep not in self._providers:
                    continue
                dep_provider = self._providers[dep]
                if dep_provider.scope is Scope.REQUEST:
                    problems.append(
                        f'  ✗ 作用域倒挂: {provider.scope.value} 级 "{key}" 依赖了 '
                        f'request 级 "{dep}"（路径: {" → ".join([*path, key, dep])}）'
                    )
                walk(dep, [*path, key])

        for key, provider in self._providers.items():
            if provider.scope is Scope.SINGLETON:
                walk(key, [])

        if problems:
            raise ContainerError("作用域校验失败：\n" + "\n".join(sorted(set(problems))))

    # ---------------- 解析 ----------------

    async def resolve(self, key: str, scope: RequestScope) -> Any:
        provider = self.provider(key)
        if provider.scope is Scope.SINGLETON and key in self._instances:
            return self._instances[key]
        if provider.scope is Scope.REQUEST and key in scope.cache:
            return scope.cache[key]

        kwargs = {dep: await self.resolve(dep, scope) for dep in provider.deps}
        instance = await provider.factory(**kwargs)

        if provider.scope is Scope.SINGLETON:
            self._instances[key] = instance
            closer = getattr(instance, "aclose", None)
            if callable(closer):
                self._singleton_closers.append(closer)
        elif provider.scope is Scope.REQUEST:
            scope.cache[key] = instance
            closer = getattr(instance, "aclose", None)
            if callable(closer):
                scope.add_closer(closer)
        return instance

    async def aclose(self) -> None:
        """关闭所有单例（需自行实现 `aclose`）。"""
        while self._singleton_closers:
            closer = self._singleton_closers.pop()
            with contextlib.suppress(Exception):
                await closer()
        self._instances.clear()
