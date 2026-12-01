"""路由：路径模板匹配 + 方法分发（404 / 405 语义与 RFC 一致）。"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from pydantic import BaseModel

from swiftapi.core.errors.base import MethodNotAllowed, NotFound
from swiftapi.core.http.params import Binding, build_plan

Handler = Callable[..., Awaitable[Any]]


def join_path(prefix: str, path: str) -> str:
    """拼接前缀与路径；`""` 视为根，`"/"` 不产生重复斜杠。"""
    if not path or path == "/":
        return prefix or "/"
    return f"{prefix}{path}"


class RouteConflictError(ValueError):
    """同一 path + method 重复注册：启动期直接失败，而不是静默覆盖。"""


def compile_path(path: str) -> tuple[re.Pattern[str], tuple[str, ...]]:
    """`/users/{user_id}` → 正则 + 参数名。参数只匹配单段，不允许跨越 `/`。"""
    names: list[str] = []
    pattern = "^"
    for segment in re.split(r"(\{[^}]+\})", path):
        if segment.startswith("{") and segment.endswith("}"):
            name = segment[1:-1]
            names.append(name)
            pattern += f"(?P<{name}>[^/]+)"
        else:
            pattern += re.escape(segment)
    return re.compile(pattern + "$"), tuple(names)


@dataclass
class Route:
    path: str
    methods: frozenset[str]
    handler: Handler
    plan: list[Binding] = field(default_factory=list)
    name: str = ""
    summary: str | None = None
    description: str | None = None
    tags: tuple[str, ...] = ()
    response_model: type[BaseModel] | None = None
    status_code: int = 200
    include_in_schema: bool = True
    regex: re.Pattern[str] = field(init=False, repr=False)
    param_names: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.response_model is not None and not (
            isinstance(self.response_model, type)
            and issubclass(self.response_model, BaseModel)
        ):
            # 裸 dict / list 注解在运行期无法校验，只会变成 500。
            # 在注册期就拒绝，错误信息直指问题（真实踩过：response_model=dict[str, int]）。
            raise TypeError(
                f"response_model 必须是 Pydantic 模型类（BaseModel 子类），"
                f"收到 {self.response_model!r}（路由 {self.path}）；"
                "需要字典响应时请定义 OutModel"
            )
        self.regex, self.param_names = compile_path(self.path)
        if not self.name:
            self.name = getattr(self.handler, "__name__", self.path)
        if not self.plan:
            self.plan = build_plan(self.handler)
        # 路径模板里的参数自动视为 Path 来源（lenient：不必强制写 Path()）
        if self.param_names:
            self.plan = [
                replace(binding, kind="path", required=True)
                if binding.kind == "query" and binding.name in self.param_names
                else binding
                for binding in self.plan
            ]

    def match(self, path: str) -> dict[str, str] | None:
        matched = self.regex.match(path)
        return matched.groupdict() if matched else None


class Router:
    def __init__(self, prefix: str = "", tags: Sequence[str] = ()) -> None:
        self.prefix = prefix.rstrip("/")
        self.tags = tuple(tags)
        self.routes: list[Route] = []

    # ---------------- 注册 ----------------

    def add_route(
        self,
        path: str,
        handler: Handler,
        *,
        methods: Iterable[str] = ("GET",),
        summary: str | None = None,
        description: str | None = None,
        tags: Sequence[str] = (),
        response_model: type[BaseModel] | None = None,
        status_code: int = 200,
        include_in_schema: bool = True,
    ) -> Route:
        method_set = frozenset({method.upper() for method in methods})
        full_path = join_path(self.prefix, path)
        for existing in self.routes:
            if existing.path == full_path and existing.methods & method_set:
                conflict = sorted(existing.methods & method_set)
                raise RouteConflictError(
                    f"路由冲突: {conflict} {existing.path} 已注册（handler: {existing.name}）"
                )

        route = Route(
            path=full_path,
            methods=frozenset({method.upper() for method in methods}),
            handler=handler,
            summary=summary or (handler.__doc__ or "").strip().split("\n")[0] or None,
            description=description or (handler.__doc__ or "").strip() or None,
            tags=tuple({*self.tags, *tags}),
            response_model=response_model,
            status_code=status_code,
            include_in_schema=include_in_schema,
        )
        self.routes.append(route)
        return route

    def api_route(
        self,
        path: str,
        *,
        methods: Iterable[str] = ("GET",),
        **kwargs: Any,
    ) -> Callable[[Handler], Handler]:
        def decorator(handler: Handler) -> Handler:
            self.add_route(path, handler, methods=methods, **kwargs)
            return handler

        return decorator

    def get(self, path: str, **kwargs: Any) -> Callable[[Handler], Handler]:
        return self.api_route(path, methods=("GET",), **kwargs)

    def post(self, path: str, **kwargs: Any) -> Callable[[Handler], Handler]:
        return self.api_route(path, methods=("POST",), **kwargs)

    def put(self, path: str, **kwargs: Any) -> Callable[[Handler], Handler]:
        return self.api_route(path, methods=("PUT",), **kwargs)

    def patch(self, path: str, **kwargs: Any) -> Callable[[Handler], Handler]:
        return self.api_route(path, methods=("PATCH",), **kwargs)

    def delete(self, path: str, **kwargs: Any) -> Callable[[Handler], Handler]:
        return self.api_route(path, methods=("DELETE",), **kwargs)

    def include_router(self, router: Router, *, prefix: str = "") -> None:
        base = f"{self.prefix}{prefix}".rstrip("/")
        for route in router.routes:
            self.routes.append(
                Route(
                    path=join_path(base, route.path),
                    methods=route.methods,
                    handler=route.handler,
                    plan=route.plan,
                    name=route.name,
                    summary=route.summary,
                    description=route.description,
                    tags=tuple({*self.tags, *route.tags}),
                    response_model=route.response_model,
                    status_code=route.status_code,
                    include_in_schema=route.include_in_schema,
                )
            )

    # ---------------- 匹配 ----------------

    def resolve(self, method: str, path: str) -> tuple[Route, dict[str, str]]:
        """字面量路由优先于带参数的路由（`/admin/x/export.csv` 不该被 `/{slug}/{id}` 抢走）。"""
        matches: list[tuple[int, Route, dict[str, str]]] = []
        allowed: set[str] = set()
        for route in self.routes:
            params = route.match(path)
            if params is None:
                continue
            allowed |= route.methods
            if method in route.methods or (method == "HEAD" and "GET" in route.methods):
                matches.append((len(route.param_names), route, params))
        if matches:
            matches.sort(key=lambda item: item[0])
            _, route, params = matches[0]
            return route, params
        if allowed:
            raise MethodNotAllowed(allowed=sorted(allowed))
        raise NotFound(f"路径不存在: {path}")
