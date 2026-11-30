"""OpenAPI 3.1 生成：路由 + Pydantic 模型 → 契约文档。

为什么自研：契约要由我们决定（多租户头、错误码、`x-` 扩展、problem+json），
而不是在框架产物上打补丁。
"""

from __future__ import annotations

import inspect
import re
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, TypeAdapter

from swiftapi.core.errors.problem import ProblemDetail
from swiftapi.core.http.routing import Route

if TYPE_CHECKING:  # pragma: no cover
    from swiftapi.core.http.app import App

_REF = "#/components/schemas/{model}"


def schema_name(model: type[BaseModel]) -> str:
    """泛型别名（Page[Item]）不能直接作为 $ref 名字：清洗成 Page_Item_。"""
    raw = getattr(model, "__name__", "Model")
    return re.sub(r"[^A-Za-z0-9_]", "_", raw).strip("_") or "Model"


def _register_schema(model: type[BaseModel], components: dict[str, Any]) -> dict[str, str]:
    schema = model.model_json_schema(ref_template=_REF)
    defs = schema.pop("$defs", {})
    components["schemas"].update(defs)
    name = schema_name(model)
    components["schemas"][name] = schema
    return {"$ref": _REF.format(model=name)}


def _field_schema(annotation: Any, components: dict[str, Any]) -> dict[str, Any]:
    if inspect.isclass(annotation) and issubclass(annotation, BaseModel):
        return _register_schema(annotation, components)
    try:
        adapter: TypeAdapter[Any] = TypeAdapter(annotation)
        return adapter.json_schema(ref_template=_REF)
    except Exception:  # 无法建模的注解退化为宽松对象
        return {}


def _parameters(route: Route, components: dict[str, Any]) -> list[dict[str, Any]]:
    parameters: list[dict[str, Any]] = []
    for binding in route.plan:
        if binding.kind not in {"path", "query", "header"}:
            continue
        parameter: dict[str, Any] = {
            "name": binding.alias,
            "in": binding.kind,
            "required": True if binding.kind == "path" else binding.required,
            "schema": _field_schema(binding.annotation, components),
        }
        if binding.default is not None:
            parameter["schema"] = {**parameter["schema"], "default": binding.default}
        parameters.append(parameter)
    return parameters


def _request_body(route: Route, components: dict[str, Any]) -> dict[str, Any] | None:
    for binding in route.plan:
        if binding.kind != "body":
            continue
        return {
            "required": True,
            "content": {"application/json": {"schema": _field_schema(binding.annotation, components)}},
        }
    return None


def _problem_response(components: dict[str, Any], description: str) -> dict[str, Any]:
    return {
        "description": description,
        "content": {"application/problem+json": {"schema": _register_schema(ProblemDetail, components)}},
    }


def _operation(route: Route, components: dict[str, Any], operation_ids: set[str]) -> dict[str, Any]:
    operation: dict[str, Any] = {
        "operationId": _unique_operation_id(route, operation_ids),
        "summary": route.summary or route.name,
        "responses": {
            str(route.status_code): {
                "description": "Successful Response",
                "content": {
                    "application/json": {
                        "schema": _field_schema(
                            route.response_model if route.response_model else Any,
                            components,
                        )
                    }
                },
            },
            "422": _problem_response(components, "Request validation failed"),
            "500": _problem_response(components, "Internal server error"),
        },
    }
    if route.description:
        operation["description"] = route.description
    if route.tags:
        operation["tags"] = list(route.tags)
    parameters = _parameters(route, components)
    if parameters:
        operation["parameters"] = parameters
    body = _request_body(route, components)
    if body is not None:
        operation["requestBody"] = body
    return operation


def _unique_operation_id(route: Route, taken: set[str]) -> str:
    """OpenAPI 要求 operationId 全局唯一；按 tag 前缀 + 冲突计数去重。"""
    base = f"{route.tags[0]}.{route.name}" if route.tags else route.name
    candidate = base
    index = 2
    while candidate in taken:
        candidate = f"{base}_{index}"
        index += 1
    taken.add(candidate)
    return candidate


def build_openapi(app: App) -> dict[str, Any]:
    components: dict[str, Any] = {"schemas": {}}
    paths: dict[str, dict[str, Any]] = {}
    operation_ids: set[str] = set()
    for route in app.router.routes:
        if not route.include_in_schema:
            continue
        entry = paths.setdefault(route.path, {})
        for method in sorted(route.methods):
            entry[method.lower()] = _operation(route, components, operation_ids)
    return {
        "openapi": "3.1.0",
        "info": {
            "title": app.title,
            "version": app.version,
            "description": app.description,
        },
        "paths": paths,
        "components": components,
    }
