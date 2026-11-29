"""文档页：服务端渲染 OpenAPI（零 CDN、零构建、无 JS 依赖）。

设计取舍：P5 不引入 Vite/React——文档页的价值是"准确 + 离线可用"，
不是交互炫技。服务端渲染 100% 由 `/openapi.json` 驱动，契约变了页面自动变。
"""

from __future__ import annotations

from html import escape
from typing import Any

_CSS = """
:root { color-scheme: light dark; --fg:#1f2328; --muted:#59636e; --line:#d1d9e0; --bg:#fff; --code:#f6f8fa; --accent:#0969da; }
@media (prefers-color-scheme: dark) { :root { --fg:#e6edf3; --muted:#9198a1; --line:#3d444d; --bg:#0d1117; --code:#161b22; --accent:#4493f8; } }
* { box-sizing: border-box; }
body { margin:0; font:15px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,"PingFang SC","Microsoft YaHei",sans-serif; color:var(--fg); background:var(--bg); }
header { padding:28px 32px; border-bottom:1px solid var(--line); }
h1 { margin:0 0 6px; font-size:24px; }
h2 { margin:36px 0 12px; font-size:19px; border-bottom:1px solid var(--line); padding-bottom:8px; }
main { max-width: 1080px; padding: 8px 32px 80px; }
.muted { color: var(--muted); }
.op { border:1px solid var(--line); border-radius:8px; padding:14px 16px; margin:12px 0; }
.method { display:inline-block; font:600 12px/1 ui-monospace,monospace; padding:5px 8px; border-radius:5px; color:#fff; margin-right:8px; }
.get{background:#1f883d}.post{background:#0969da}.put{background:#9a6700}.patch{background:#8250df}.delete{background:#cf222e}
.path { font:600 14px ui-monospace,monospace; }
code { background:var(--code); padding:2px 5px; border-radius:4px; font:13px ui-monospace,monospace; }
table { border-collapse: collapse; width:100%; margin:8px 0 4px; font-size:14px; }
th,td { text-align:left; padding:6px 10px; border-bottom:1px solid var(--line); vertical-align:top; }
th { color:var(--muted); font-weight:600; }
.tag { display:inline-block; font-size:12px; color:var(--muted); border:1px solid var(--line); border-radius:999px; padding:1px 8px; margin-left:6px; }
footer { padding:24px 32px; border-top:1px solid var(--line); color:var(--muted); font-size:13px; }
"""


def _schema_label(schema: dict[str, Any]) -> str:
    if not schema:
        return "—"
    ref = schema.get("$ref")
    if ref:
        return f"`{ref.split('/')[-1]}`"
    if "type" in schema:
        extra = ""
        if schema.get("format"):
            extra = f" ({schema['format']})"
        return f"{schema['type']}{extra}"
    return "—"


def _params_table(operation: dict[str, Any]) -> str:
    params = operation.get("parameters") or []
    if not params:
        return ""
    rows = "".join(
        f"<tr><td><code>{escape(str(item.get('name', '')))}</code></td>"
        f"<td>{escape(str(item.get('in', '')))}</td>"
        f"<td>{'是' if item.get('required') else '否'}</td>"
        f"<td><code>{escape(str(item.get('schema', {}).get('type', '—')))}</code></td></tr>"
        for item in params
    )
    return (
        "<table><thead><tr><th>参数</th><th>位置</th><th>必填</th><th>类型</th></tr></thead>"
        f"<tbody>{rows}</tbody></table>"
    )


def _body_block(operation: dict[str, Any]) -> str:
    body = operation.get("requestBody")
    if not body:
        return ""
    schema = body.get("content", {}).get("application/json", {}).get("schema", {})
    return f"<p class='muted'>请求体：{_schema_label(schema)}</p>"


def _responses(operation: dict[str, Any]) -> str:
    responses = operation.get("responses") or {}
    return "<p class='muted'>响应：" + " · ".join(escape(code) for code in responses) + "</p>"


def render_docs(spec: dict[str, Any], *, title: str | None = None) -> str:
    info = spec.get("info", {})
    page_title = title or info.get("title", "API")
    version = escape(str(info.get("version", "")))

    groups: dict[str, list[tuple[str, str, dict[str, Any]]]] = {}
    for path, operations in sorted(spec.get("paths", {}).items()):
        for method, operation in sorted(operations.items()):
            tags = operation.get("tags") or ["default"]
            for tag in tags:
                groups.setdefault(str(tag), []).append((method, path, operation))

    sections: list[str] = []
    for tag, items in groups.items():
        blocks: list[str] = [f"<h2>{escape(tag)}</h2>"]
        for method, path, operation in items:
            summary = escape(str(operation.get("summary") or operation.get("operationId") or ""))
            operation_id = escape(str(operation.get("operationId") or ""))
            description = escape(str(operation.get("description") or "")).split("\n")[0]
            blocks.append(
                "<div class='op'>"
                f"<div><span class='method {escape(method)}'>{escape(method.upper())}</span>"
                f"<span class='path'>{escape(path)}</span></div>"
                f"<p><strong>{summary}</strong>"
                + (f"<br><span class='muted'>{description}</span>" if description else "")
                + (f"<br><span class='muted'>operationId: <code>{operation_id}</code></span>" if operation_id else "")
                + "</p>"
                + _params_table(operation)
                + _body_block(operation)
                + _responses(operation)
                + "</div>"
            )
        sections.append("".join(blocks))

    schema_names = sorted((spec.get("components", {}).get("schemas") or {}).keys())
    schema_html = ""
    if schema_names:
        schema_items = "".join(f"<li><code>{escape(name)}</code></li>" for name in schema_names)
        schema_html = f"<h2>数据模型</h2><ul>{schema_items}</ul>"

    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(page_title)} · API 文档</title>
<style>{_CSS}</style></head>
<body>
<header><h1>{escape(page_title)} <span class="tag">v{version}</span></h1>
<p class="muted">由 <code>/openapi.json</code> 服务端渲染 · 无 CDN · 可离线浏览</p></header>
<main>{''.join(sections)}{schema_html}</main>
<footer>契约版本 {version} · <a href="/openapi.json">/openapi.json</a></footer>
</body></html>"""


__all__ = ["render_docs"]
