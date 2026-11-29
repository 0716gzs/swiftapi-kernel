"""从 OpenAPI 生成 TypeScript 类型：契约单一源头的最后一环。

只依赖 `/openapi.json`，不读 Python 代码——保证"文档写的就是前端拿到的"。
"""

from __future__ import annotations

from typing import Any

_TS_TYPES = {
    "string": "string",
    "integer": "number",
    "number": "number",
    "boolean": "boolean",
    "null": "null",
}


def _ts_type(schema: dict[str, Any]) -> str:
    if not schema:
        return "unknown"
    if "$ref" in schema:
        return str(schema["$ref"]).split("/")[-1]
    if "anyOf" in schema:
        return " | ".join(_ts_type(item) for item in schema["anyOf"])
    if schema.get("enum"):
        return " | ".join(f'"{value}"' for value in schema["enum"])
    schema_type = schema.get("type")
    if schema_type == "array":
        item = _ts_type(schema.get("items", {}))
        return f"({item})[]" if " | " in item else f"{item}[]"
    if schema_type == "object" or "properties" in schema:
        properties = schema.get("properties") or {}
        if not properties:
            return "Record<string, unknown>"
        body = "; ".join(
            f"{name}{'?' if name not in schema.get('required', []) else ''}: {_ts_type(value)}"
            for name, value in properties.items()
        )
        return "{ " + body + " }"
    return _TS_TYPES.get(str(schema_type), "unknown")


def _interface(name: str, schema: dict[str, Any]) -> str:
    required = set(schema.get("required", []))
    lines = [f"export interface {name} {{"]
    for prop, prop_schema in (schema.get("properties") or {}).items():
        optional = "" if prop in required else "?"
        lines.append(f"  {prop}{optional}: {_ts_type(prop_schema)};")
    lines.append("}")
    return "\n".join(lines)


def generate_typescript(spec: dict[str, Any]) -> str:
    chunks: list[str] = [
        "// AUTO-GENERATED from /openapi.json — do not edit by hand.",
        f"// API: {spec.get('info', {}).get('title', '')} v{spec.get('info', {}).get('version', '')}",
        "",
    ]

    schemas = (spec.get("components") or {}).get("schemas") or {}
    for name, schema in sorted(schemas.items()):
        chunks.append(_interface(name, schema))
        chunks.append("")

    chunks.append("export interface ApiOperations {")
    for path, operations in sorted((spec.get("paths") or {}).items()):
        for method, operation in sorted(operations.items()):
            operation_id = operation.get("operationId") or f"{method}_{path}"
            body_schema = (
                operation.get("requestBody", {})
                .get("content", {})
                .get("application/json", {})
                .get("schema")
            )
            response_schema = (
                (operation.get("responses", {}).get("200") or operation.get("responses", {}).get("201"))
                or {}
            ).get("content", {}).get("application/json", {}).get("schema")
            chunks.append(f'  "{operation_id}": {{')
            chunks.append(f'    method: "{method.upper()}";')
            chunks.append(f'    path: "{path}";')
            if body_schema:
                chunks.append(f"    body: {_ts_type(body_schema)};")
            if response_schema:
                chunks.append(f"    response: {_ts_type(response_schema)};")
            chunks.append("  };")
    chunks.append("}")
    chunks.append("")
    return "\n".join(chunks)


__all__ = ["generate_typescript"]
