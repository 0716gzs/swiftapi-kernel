"""工单用例：事务边界、授权、事件——业务只在这一层。"""

from __future__ import annotations

from uuid import UUID

from examples.helpdesk.models import Comment, Ticket, TicketStatus
from examples.helpdesk.schemas import CommentCreate, TicketCreate, TicketUpdate
from swiftapi.core.db.unit_of_work import UnitOfWork
from swiftapi.core.errors.base import PermissionDenied
from swiftapi.core.messaging.base import EventEnvelope
from swiftapi.core.messaging.outbox import add_event
from swiftapi.core.security.principal import Principal
from swiftapi.db import CRUDBase

TICKET_CREATED = "helpdesk.ticket.created"
TICKET_CLOSED = "helpdesk.ticket.closed"
COMMENT_ADDED = "helpdesk.comment.added"

TICKETS = CRUDBase(Ticket)
COMMENTS = CRUDBase(Comment)


class TicketNotFound(Exception):
    pass


class TicketService:
    def __init__(self, uow: UnitOfWork) -> None:
        self.uow = uow

    async def create(self, payload: TicketCreate, *, tenant_id: UUID, actor: Principal) -> Ticket:
        if not actor.can("helpdesk:write"):
            raise PermissionDenied("只有客服可以建单")
        async with self.uow:
            ticket = await TICKETS.create(
                self.uow.session, payload.model_dump(), tenant_id=tenant_id
            )
            await add_event(
                self.uow.session,
                EventEnvelope(
                    event_type=TICKET_CREATED,
                    tenant_id=tenant_id,
                    payload={"ticket_id": str(ticket.id), "subject": ticket.subject},
                ),
            )
        return ticket

    async def list(
        self, *, tenant_id: UUID, status: str | None = None, limit: int = 20, offset: int = 0
    ) -> tuple[list[Ticket], int]:
        async with self.uow:
            filters = {"status": status} if status else None
            return await TICKETS.list(
                self.uow.session,
                tenant_id=tenant_id,
                filters=filters,
                order_by="-created_at",
                limit=limit,
                offset=offset,
            )

    async def get(self, ticket_id: UUID, *, tenant_id: UUID) -> Ticket:
        async with self.uow:
            ticket = await TICKETS.get(self.uow.session, ticket_id, tenant_id=tenant_id)
        if ticket is None:
            raise TicketNotFound(str(ticket_id))
        return ticket

    async def update(
        self, ticket_id: UUID, payload: TicketUpdate, *, tenant_id: UUID, actor: Principal
    ) -> Ticket:
        if not actor.can("helpdesk:write"):
            raise PermissionDenied("只有客服可以修改")
        async with self.uow:
            ticket = await TICKETS.get(self.uow.session, ticket_id, tenant_id=tenant_id)
            if ticket is None:
                raise TicketNotFound(str(ticket_id))
            await TICKETS.update(self.uow.session, ticket, payload)
        return ticket

    async def close(self, ticket_id: UUID, *, tenant_id: UUID, actor: Principal) -> Ticket:
        if not actor.can("helpdesk:write"):
            raise PermissionDenied("只有客服可以关单")
        async with self.uow:
            ticket = await TICKETS.get(self.uow.session, ticket_id, tenant_id=tenant_id)
            if ticket is None:
                raise TicketNotFound(str(ticket_id))
            ticket.status = TicketStatus.CLOSED.value
            await self.uow.session.flush()
            await add_event(
                self.uow.session,
                EventEnvelope(
                    event_type=TICKET_CLOSED,
                    tenant_id=tenant_id,
                    payload={"ticket_id": str(ticket.id)},
                ),
            )
        return ticket

    async def add_comment(
        self, ticket_id: UUID, payload: CommentCreate, *, tenant_id: UUID, actor: Principal
    ) -> Comment:
        if not actor.can("helpdesk:comment") and not actor.can("helpdesk:write"):
            raise PermissionDenied("无权评论")
        async with self.uow:
            ticket = await TICKETS.get(self.uow.session, ticket_id, tenant_id=tenant_id)
            if ticket is None:
                raise TicketNotFound(str(ticket_id))
            comment = await COMMENTS.create(
                self.uow.session,
                {"ticket_id": ticket_id, "author_id": actor.subject, "body": payload.body},
                tenant_id=tenant_id,
            )
            await add_event(
                self.uow.session,
                EventEnvelope(
                    event_type=COMMENT_ADDED,
                    tenant_id=tenant_id,
                    payload={"ticket_id": str(ticket_id), "comment_id": str(comment.id)},
                ),
            )
        return comment

    async def list_comments(self, ticket_id: UUID, *, tenant_id: UUID) -> list[Comment]:
        async with self.uow:
            rows, _ = await COMMENTS.list(
                self.uow.session,
                tenant_id=tenant_id,
                filters={"ticket_id": ticket_id},
                order_by="created_at",
                limit=100,
            )
        return rows
