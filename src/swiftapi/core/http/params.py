"""参数绑定：把 HTTP 输入变成已校验的 Python 对象。

四种来源 + 两种组合：

    async def handler(
        request: Request,                       # 显式注入
        user_id: UUID = Path(),                 # 路径参数
        limit: int = Query(20),                 # 查询参数
        authorization: str = Header(),          # 请求头
        payload: UserCreate = Body(),           # 请求体（Pydantic 校验）
        principal: Principal = Depends(current_user),  # 依赖
    ) -> ...: ...

设计取舍：不做"魔法注解"（如 `Annotated[T, Query()]` 的复杂组合），
显式 marker 更容易被静态检查与文档生成理解。
"""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, Any, get_args, get_origin, get_type_hints

from pydantic import BaseModel, TypeAdapter, ValidationError

from swiftapi.core.container import ContainerError
from swiftapi.core.errors.problem import FieldError
from swiftapi.core.errors.validation import RequestValidationError
from swiftapi.core.http.request import Request

_UNSET: Any = object()
_ADAPTER_CACHE: dict[Any, TypeAdapter[Any]] = {}


def _adapter(annotation: Any) -> TypeAdapter[Any]:
    adapter = _ADAPTER_CACHE.get(annotation)
    if adapter is None:
        adapter = TypeAdapter(annotation)
        _ADAPTER_CACHE[annotation] = adapter
    return adapter


class Marker:
    """参数来源标记。"""

    kind: str = "query"

    def __init__(self, default: Any = _UNSET, *, alias: str | None = None) -> None:
        self.default = default
        self.alias = alias

    @property
    def required(self) -> bool:
        return self.default is _UNSET


class Path(Marker):
    kind = "path"


class Query(Marker):
    kind = "query"


class Header(Marker):
    kind = "header"


class Body(Marker):
    kind = "body"


class Depends:
    """依赖：从容器解析（推荐）或直接调用一个函数。

        service: UserService = Depends("user_service")     # 容器 key，支持请求作用域
        principal: Principal = Depends(current_principal)  # 纯函数，无状态
    """

    def __init__(self, dependency: str | Callable[..., Any]) -> None:
        self.key: str | None = dependency if isinstance(dependency, str) else None
        self.dependency: Callable[..., Any] | None = (
            None if isinstance(dependency, str) else dependency
        )


@dataclass(frozen=True, slots=True)
class Binding:
    name: str
    kind: str  # request / path / query / header / body / depends
    alias: str
    required: bool
    annotation: Any
    default: Any = None
    is_model: bool = False
    dependency: Callable[..., Any] | None = None
    key: str | None = None


def _is_model(annotation: Any) -> bool:
    return inspect.isclass(annotation) and issubclass(annotation, BaseModel)


def build_plan(handler: Callable[..., Any]) -> list[Binding]:
    """在注册期解析签名，运行期不再做反射。"""
    try:
        hints = get_type_hints(handler, include_extras=True)
    except Exception:  # 注解无法解析时退回原始注解，不让注册期崩溃
        hints = {}
    bindings: list[Binding] = []
    for name, parameter in inspect.signature(handler).parameters.items():
        if parameter.kind in (parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD):
            raise TypeError(f"{handler.__name__} 不接受 *args/**kwargs 参数")
        annotation = hints.get(name, parameter.annotation)
        default = parameter.default

        # 支持 Annotated[T, Depends("key")] / Annotated[T, Query()]
        metadata: tuple[Any, ...] = ()
        if get_origin(annotation) is Annotated:
            base, *metadata_items = get_args(annotation)
            metadata = tuple(metadata_items)
            annotation = base

        annotated_depends = next((item for item in metadata if isinstance(item, Depends)), None)
        annotated_marker = next((item for item in metadata if isinstance(item, Marker)), None)

        if annotated_depends is not None:
            bindings.append(
                Binding(
                    name=name,
                    kind="depends",
                    alias=name,
                    required=True,
                    annotation=Any,
                    dependency=annotated_depends.dependency,
                    key=annotated_depends.key,
                )
            )
            continue

        if isinstance(default, Depends):
            bindings.append(
                Binding(
                    name=name,
                    kind="depends",
                    alias=name,
                    required=True,
                    annotation=Any,
                    dependency=default.dependency,
                    key=default.key,
                )
            )
            continue

        if annotation is Request:
            bindings.append(Binding(name=name, kind="request", alias=name, required=True, annotation=Request))
            continue

        marker = annotated_marker or (default if isinstance(default, Marker) else None)
        kind = marker.kind if marker else None
        alias = (marker.alias if marker else None) or name

        if kind is None:
            if _is_model(annotation) or annotation in {dict, list}:
                kind = "body"
            elif default is inspect.Parameter.empty:
                kind = "query"
            else:
                kind = "query"

        # 标记无默认值、但 Python 形参有默认值时，视为可选（依形参默认值）
        required = marker.required and default is inspect.Parameter.empty if marker else default is inspect.Parameter.empty
        default_value = None if (marker and marker.required) or default is inspect.Parameter.empty else (
            marker.default if marker and marker.default is not _UNSET else default
        )
        bindings.append(
            Binding(
                name=name,
                kind=kind,
                alias=alias,
                required=required,
                annotation=annotation,
                default=default_value,
                is_model=_is_model(annotation),
            )
        )
    return bindings


async def _resolve_dependency(
    binding: Binding,
    request: Request,
    container: Any,
    request_scope: Any,
) -> Any:
    if binding.key is not None:
        if container is None or request_scope is None:
            raise ContainerError(
                f'Depends("{binding.key}") 需要容器，但当前 App 未挂载 container'
            )
        return await container.resolve(binding.key, request_scope)
    assert binding.dependency is not None
    return await _call_dependency(binding.dependency, request)


async def _call_dependency(dependency: Callable[..., Any], request: Request) -> Any:
    result = dependency(request)
    if inspect.isawaitable(result):
        return await result
    return result


async def _parse_model(raw: Any, annotation: Any, location: str) -> Any:
    adapter = _adapter(annotation)
    try:
        return adapter.validate_python(raw)
    except ValidationError as exc:
        raise RequestValidationError(
            [
                FieldError(loc=[location, *map(str, error.get("loc", ()))], msg=str(error.get("msg")), type=str(error.get("type")))
                for error in exc.errors()
            ]
        ) from exc


async def resolve(
    plan: list[Binding],
    request: Request,
    *,
    container: Any = None,
    request_scope: Any = None,
) -> dict[str, Any]:
    """按 plan 绑定参数；任一失败抛 RequestValidationError（422）。"""
    kwargs: dict[str, Any] = {}
    errors: list[FieldError] = []

    for binding in plan:
        if binding.kind == "request":
            kwargs[binding.name] = request
            continue
        if binding.kind == "depends":
            kwargs[binding.name] = await _resolve_dependency(binding, request, container, request_scope)
            continue
        if binding.kind == "body":
            raw_body = await request.json()
            try:
                kwargs[binding.name] = await _parse_model(raw_body, binding.annotation, "body")
            except RequestValidationError as exc:
                errors.extend(exc.errors)
            continue

        raw: str | None
        if binding.kind == "path":
            raw = request.path_params.get(binding.alias)
        elif binding.kind == "header":
            raw = request.headers.get(binding.alias)
        else:
            raw = request.query_params.get(binding.alias)

        if raw is None or raw == "":
            if binding.required:
                errors.append(
                    FieldError(
                        loc=[binding.kind, binding.alias],
                        msg="Field required",
                        type="missing",
                    )
                )
            else:
                kwargs[binding.name] = binding.default
            continue

        adapter = _adapter(binding.annotation)
        try:
            kwargs[binding.name] = adapter.validate_python(raw)
        except ValidationError as exc:
            errors.extend(
                FieldError(
                    loc=[binding.kind, binding.alias, *map(str, error.get("loc", ()))],
                    msg=str(error.get("msg")),
                    type=str(error.get("type")),
                )
                for error in exc.errors()
            )

    if errors:
        raise RequestValidationError(errors)
    return kwargs


Dependency = Callable[[Request], Awaitable[Any] | Any]
__all__ = [
    "Binding",
    "Body",
    "Depends",
    "Header",
    "Path",
    "Query",
    "build_plan",
    "resolve",
]
