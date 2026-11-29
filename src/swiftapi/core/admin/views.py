"""后台视图：服务端渲染（无 JS 也能用），列表 / 详情 / 编辑 + 审计。"""

from __future__ import annotations

from html import escape
from typing import Annotated, Any
from uuid import UUID

from sqlalchemy import select

from swiftapi.config.settings import Settings
from swiftapi.core.admin.audit import diff_changes, record
from swiftapi.core.admin.registry import AdminModel, AdminRegistry
from swiftapi.core.admin.security import ip_allowed, issue_csrf, verify_csrf
from swiftapi.core.db.unit_of_work import UnitOfWork
from swiftapi.core.errors.base import NotFound, PermissionDenied
from swiftapi.core.http import Depends, HTMLResponse, Query, Request, Response, Router
from swiftapi.core.security.principal import Principal, require_permission
from swiftapi.core.tenant.context import current_tenant

_CSS = """
body{font:14px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC",sans-serif;margin:24px;color:#1f2328;background:#fff}
h1{font-size:20px;margin:0 0 16px} h2{font-size:16px;margin:24px 0 8px}
table{border-collapse:collapse;width:100%;max-width:960px}
th,td{border-bottom:1px solid #d1d9e0;padding:8px 10px;text-align:left}
th{color:#59636e;font-weight:600} a{color:#0969da;text-decoration:none}
form{max-width:520px} label{display:block;margin:12px 0 4px;color:#59636e}
input,select{width:100%;padding:6px 8px;border:1px solid #d1d9e0;border-radius:6px;font:inherit}
button{margin-top:16px;padding:8px 14px;border:0;border-radius:6px;background:#0969da;color:#fff;font:inherit;cursor:pointer}
.note{color:#59636e;margin:8px 0 0} .err{color:#cf222e}
"""


def _page(title: str, body: str) -> str:
    return (
        "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
        f"<title>{escape(title)}</title><style>{_CSS}</style></head>"
        f"<body><h1>{escape(title)}</h1>{body}</body></html>"
    )


def _render_list(item: AdminModel, rows: list[Any], *, base: str) -> str:
    head = "".join(f"<th>{escape(field)}</th>" for field in item.list_fields)
    body = ""
    for row in rows:
        cells = "".join(
            f"<td><a href='{escape(base)}/{escape(item.slug)}/{escape(str(getattr(row, field)))}'>"
            f"{escape(str(getattr(row, field)))}</a></td>"
            for field in item.list_fields
        )
        body += f"<tr>{cells}</tr>"
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def _render_form(
    item: AdminModel, row: Any, csrf: str, principal: Principal
) -> str:
    fields = ""
    for name in item.form_schema.model_fields:
        current = getattr(row, name, "")
        value = "" if current is None else str(current)
        fields += (
            f"<label for='{escape(name)}'>{escape(name)}</label>"
            f"<input id='{escape(name)}' name='{escape(name)}' value='{escape(value)}'>"
        )
    action = f"/admin/{escape(item.slug)}/{escape(str(row.id))}"
    return (
        f"<form method='post' action='{action}'>"
        f"<input type='hidden' name='csrf' value='{escape(csrf)}'>"
        f"{fields}<button type='submit'>保存</button></form>"
        f"<p class='note'>操作人：{escape(principal.subject.hex[:8])}</p>"
    )


def build_admin_router(
    settings: Settings, registry: AdminRegistry
) -> Router:
    router = Router(tags=("admin",))

    def _guard(request: Request) -> None:
        if not ip_allowed(settings, request):
            raise NotFound("后台不存在")  # 不暴露存在性

    @router.get(settings.admin.path, include_in_schema=False)
    async def index(
        request: Request,
        principal: Annotated[Principal, Depends(require_permission("admin:view"))],
    ) -> Response:
        _guard(request)
        links = "".join(
            f"<li><a href='{escape(settings.admin.path)}/{escape(item.slug)}'>{escape(item.slug)}</a></li>"
            for item in registry.all()
        )
        return HTMLResponse(_page("管理后台", f"<ul>{links}</ul>"))

    @router.get(f"{settings.admin.path}/{{slug}}", include_in_schema=False)
    async def list_view(
        request: Request,
        slug: str,
        uow: Annotated[UnitOfWork, Depends("uow")],
        principal: Annotated[Principal, Depends(require_permission("admin:view"))],
        q: Annotated[str | None, Query()] = None,
        limit: Annotated[int, Query(50)] = 50,
        offset: Annotated[int, Query(0)] = 0,
    ) -> Response:
        _guard(request)
        item = registry.get(slug)
        if item is None:
            raise NotFound(f"未注册的后台模型: {slug}")
        tenant = current_tenant()
        async with uow:
            stmt = select(item.model).limit(min(max(limit, 1), 200)).offset(max(offset, 0))
            if item.search_field and q:
                column = getattr(item.model, item.search_field)
                stmt = stmt.where(column.like(f"%{q}%"))
            rows = list((await uow.session.execute(stmt)).scalars())
        body = (
            f"<form method='get'><input name='q' value='{escape(q or '')}' placeholder='搜索'>"
            "<button type='submit'>搜索</button></form>"
            + _render_list(item, rows, base=settings.admin.path)
            + f"<p class='note'>tenant: {escape(tenant.slug if tenant else '-')}</p>"
        )
        return HTMLResponse(_page(f"管理后台 · {slug}", body))

    @router.get(f"{settings.admin.path}/{{slug}}/{{obj_id}}", include_in_schema=False)
    async def detail(
        request: Request,
        slug: str,
        obj_id: str,
        uow: Annotated[UnitOfWork, Depends("uow")],
        principal: Annotated[Principal, Depends(require_permission("admin:view"))],
    ) -> Response:
        _guard(request)
        item = registry.get(slug)
        if item is None:
            raise NotFound(f"未注册的后台模型: {slug}")
        async with uow:
            row = await uow.session.get(item.model, UUID(obj_id))
            if row is None:
                raise NotFound(f"{slug}/{obj_id} 不存在")
            body = _render_form(item, row, issue_csrf(settings, str(principal.subject)), principal)
            body += "<h2>审计历史</h2><p class='note'>（P5.1 展示最近 20 条）</p>"
        return HTMLResponse(_page(f"管理后台 · {slug} · {obj_id}", body))

    @router.post(f"{settings.admin.path}/{{slug}}/{{obj_id}}", include_in_schema=False)
    async def update(
        request: Request,
        slug: str,
        obj_id: str,
        uow: Annotated[UnitOfWork, Depends("uow")],
        principal: Annotated[Principal, Depends(require_permission("admin:edit"))],
    ) -> Response:
        _guard(request)
        item = registry.get(slug)
        if item is None:
            raise NotFound(f"未注册的后台模型: {slug}")
        if not item.can_edit:
            raise PermissionDenied("该模型不允许后台编辑")

        form = await request.form()
        if not verify_csrf(settings, str(principal.subject), form.get("csrf", "")):
            raise PermissionDenied("CSRF 校验失败")

        data = item.form_schema.model_validate(
            {key: value for key, value in form.items() if key != "csrf" and value != ""}
        )
        changes: dict[str, Any] = {}
        async with uow:
            row = await uow.session.get(item.model, UUID(obj_id))
            if row is None:
                raise NotFound(f"{slug}/{obj_id} 不存在")
            before = {key: getattr(row, key, None) for key in data.model_fields_set}
            for key, value in data.model_dump(exclude_unset=True).items():
                setattr(row, key, value)
            await uow.session.flush()
            after = {key: getattr(row, key, None) for key in data.model_fields_set}
            changes = diff_changes(before, after)
            await record(
                uow.session,
                actor_id=str(principal.subject),
                action="update",
                model=slug,
                object_id=obj_id,
                changes=changes,
                trace_id=request.state.get("trace_id"),
            )
        return HTMLResponse(
            _page("已保存", f"<p>已更新 {escape(slug)}/{escape(obj_id)}（{len(changes)} 个字段）</p>")
        )

    return router


__all__ = ["build_admin_router"]
