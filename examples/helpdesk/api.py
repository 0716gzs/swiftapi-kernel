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
from swiftapi.config.constants import DEFAULT_TENANT_ID
from swiftapi.core.http import Depends, Query, Request, Router
from swiftapi.core.security.principal import Principal, require_permission
from swiftapi.core.tenant.context import current_tenant
from swiftapi.db import UnitOfWork

router = Router(prefix="/tickets", tags=("tickets",))


def tenant_of(request: Request) -> UUID:
    context = current_tenant()
    if context is not None:
        return context.id
    fallback = request.state.get("tenant_id")
    return UUID(str(fallback)) if fallback else DEFAULT_TENANT_ID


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
            payload, tenant_id=tenant_of(request), actor=principal
        )
    except TicketNotFound as exc:
        raise _not_found(exc) from exc
    return TicketOut.model_validate(ticket, from_attributes=True)


@router.get("", summary="工单列表")
async def list_tickets(
    request: Request,
    uow: Annotated[UnitOfWork, Depends("uow")],
    principal: Annotated[Principal, Depends(require_permission("helpdesk:read"))],
    status: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(20)] = 20,
    offset: Annotated[int, Query(0)] = 0,
) -> dict[str, object]:
    rows, total = await TicketService(uow).list(
        tenant_id=tenant_of(request), status=status, limit=limit, offset=offset
    )
    return {
        "items": [TicketOut.model_validate(row, from_attributes=True).model_dump(mode="json") for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/{ticket_id}", summary="工单详情", response_model=TicketOut)
async def get_ticket(
    request: Request,
    ticket_id: UUID,
    uow: Annotated[UnitOfWork, Depends("uow")],
    principal: Annotated[Principal, Depends(require_permission("helpdesk:read"))],
) -> TicketOut:
    try:
        ticket = await TicketService(uow).get(ticket_id, tenant_id=tenant_of(request))
    except TicketNotFound as exc:
        raise _not_found(exc) from exc
    return TicketOut.model_validate(ticket, from_attributes=True)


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
            ticket_id, payload, tenant_id=tenant_of(request), actor=principal
        )
    except TicketNotFound as exc:
        raise _not_found(exc) from exc
    return TicketOut.model_validate(ticket, from_attributes=True)


@router.post("/{ticket_id}/close", summary="关闭工单", response_model=TicketOut)
async def close_ticket(
    request: Request,
    ticket_id: UUID,
    uow: Annotated[UnitOfWork, Depends("uow")],
    principal: Annotated[Principal, Depends(require_permission("helpdesk:write"))],
) -> TicketOut:
    try:
        ticket = await TicketService(uow).close(
            ticket_id, tenant_id=tenant_of(request), actor=principal
        )
    except TicketNotFound as exc:
        raise _not_found(exc) from exc
    return TicketOut.model_validate(ticket, from_attributes=True)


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
            ticket_id, payload, tenant_id=tenant_of(request), actor=principal
        )
    except TicketNotFound as exc:
        raise _not_found(exc) from exc
    return CommentOut.model_validate(comment, from_attributes=True)


@router.get("/{ticket_id}/comments", summary="评论列表")
async def list_comments(
    request: Request,
    ticket_id: UUID,
    uow: Annotated[UnitOfWork, Depends("uow")],
    principal: Annotated[Principal, Depends(require_permission("helpdesk:read"))],
) -> dict[str, object]:
    rows = await TicketService(uow).list_comments(ticket_id, tenant_id=tenant_of(request))
    return {
        "items": [CommentOut.model_validate(row, from_attributes=True).model_dump(mode="json") for row in rows],
        "total": len(rows),
    }
