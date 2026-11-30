"""工单接口：HTTP 适配层，零业务逻辑。"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from examples.helpdesk.schemas import (
    CommentCreate,
    CommentOut,
    TicketCreate,
    TicketOut,
    TicketUpdate,
)
from examples.helpdesk.service import TicketNotFound, TicketService
from swiftapi.core.http import Depends, Query, Request, Router
from swiftapi.core.http.pagination import Page, to_page
from swiftapi.core.security.principal import Principal, require_permission
from swiftapi.core.tenant.context import current_tenant_id
from swiftapi.db import UnitOfWork

router = Router(prefix="/tickets", tags=("tickets",))


def _not_found(exc: TicketNotFound) -> Exception:
    from swiftapi.core.errors.base import NotFound

    return NotFound(f"工单不存在: {exc}")


@router.post("", summary="创建工单", status_code=201, response_model=TicketOut)
async def create_ticket(
    request: Request,
    payload: TicketCreate,
    uow: Annotated[UnitOfWork, Depends("uow")],
    principal: Annotated[Principal, Depends(require_permission("helpdesk:write"))],
) -> TicketOut:
    try:
        ticket = await TicketService(uow).create(
            payload, tenant_id=current_tenant_id(), actor=principal
        )
    except TicketNotFound as exc:
        raise _not_found(exc) from exc
    return TicketOut.model_validate(ticket)


@router.get("", summary="工单列表", response_model=Page[TicketOut])
async def list_tickets(
    request: Request,
    uow: Annotated[UnitOfWork, Depends("uow")],
    principal: Annotated[Principal, Depends(require_permission("helpdesk:read"))],
    status: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(20)] = 20,
    offset: Annotated[int, Query(0)] = 0,
) -> dict[str, object]:
    rows, total = await TicketService(uow).list(
        tenant_id=current_tenant_id(), status=status, limit=limit, offset=offset
    )
    return to_page(rows, total, limit=limit, offset=offset, schema=TicketOut)


@router.get("/{ticket_id}", summary="工单详情", response_model=TicketOut)
async def get_ticket(
    request: Request,
    ticket_id: UUID,
    uow: Annotated[UnitOfWork, Depends("uow")],
    principal: Annotated[Principal, Depends(require_permission("helpdesk:read"))],
) -> TicketOut:
    try:
        ticket = await TicketService(uow).get(ticket_id, tenant_id=current_tenant_id())
    except TicketNotFound as exc:
        raise _not_found(exc) from exc
    return TicketOut.model_validate(ticket)


@router.patch("/{ticket_id}", summary="更新工单", response_model=TicketOut)
async def update_ticket(
    request: Request,
    ticket_id: UUID,
    payload: TicketUpdate,
    uow: Annotated[UnitOfWork, Depends("uow")],
    principal: Annotated[Principal, Depends(require_permission("helpdesk:write"))],
) -> TicketOut:
    try:
        ticket = await TicketService(uow).update(
            ticket_id, payload, tenant_id=current_tenant_id(), actor=principal
        )
    except TicketNotFound as exc:
        raise _not_found(exc) from exc
    return TicketOut.model_validate(ticket)


@router.post("/{ticket_id}/close", summary="关闭工单", response_model=TicketOut)
async def close_ticket(
    request: Request,
    ticket_id: UUID,
    uow: Annotated[UnitOfWork, Depends("uow")],
    principal: Annotated[Principal, Depends(require_permission("helpdesk:write"))],
) -> TicketOut:
    try:
        ticket = await TicketService(uow).close(
            ticket_id, tenant_id=current_tenant_id(), actor=principal
        )
    except TicketNotFound as exc:
        raise _not_found(exc) from exc
    return TicketOut.model_validate(ticket)


@router.post("/{ticket_id}/comments", summary="追加评论", status_code=201, response_model=CommentOut)
async def add_comment(
    request: Request,
    ticket_id: UUID,
    payload: CommentCreate,
    uow: Annotated[UnitOfWork, Depends("uow")],
    principal: Annotated[Principal, Depends(require_permission("helpdesk:comment"))],
) -> CommentOut:
    try:
        comment = await TicketService(uow).add_comment(
            ticket_id, payload, tenant_id=current_tenant_id(), actor=principal
        )
    except TicketNotFound as exc:
        raise _not_found(exc) from exc
    return CommentOut.model_validate(comment)


@router.get("/{ticket_id}/comments", summary="评论列表")
async def list_comments(
    request: Request,
    ticket_id: UUID,
    uow: Annotated[UnitOfWork, Depends("uow")],
    principal: Annotated[Principal, Depends(require_permission("helpdesk:read"))],
) -> dict[str, object]:
    rows = await TicketService(uow).list_comments(ticket_id, tenant_id=current_tenant_id())
    return to_page(rows, len(rows), limit=len(rows) or 1, offset=0, schema=CommentOut)
