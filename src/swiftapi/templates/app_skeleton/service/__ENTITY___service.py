"""__ENTITY__ 用例：事务边界只在 service 层。"""

from __future__ import annotations

from uuid import UUID

from swiftapi.core.db.unit_of_work import UnitOfWork

from __PROJECT__.apps.__APP__.crud.crud___ENTITY__ import __ENTITY___crud
from __PROJECT__.apps.__APP__.model.__ENTITY__ import __ENTITY_CLASS__
from __PROJECT__.apps.__APP__.schema.__ENTITY__ import (
    __ENTITY_CLASS__Create,
    __ENTITY_CLASS__Update,
)


class __ENTITY_CLASS__Service:
    def __init__(self, uow: UnitOfWork) -> None:
        self.uow = uow

    async def create(self, payload: __ENTITY_CLASS__Create) -> __ENTITY_CLASS__:
        async with self.uow:
            return await __ENTITY___crud.create(self.uow.session, payload)

    async def list(self, *, limit: int = 20, offset: int = 0) -> tuple[list[__ENTITY_CLASS__], int]:
        async with self.uow:
            return await __ENTITY___crud.list(
                self.uow.session, order_by="-created_at", limit=limit, offset=offset
            )

    async def get(self, row_id: UUID) -> __ENTITY_CLASS__:
        async with self.uow:
            return await __ENTITY___crud.get_or_raise(self.uow.session, row_id)

    async def update(self, row_id: UUID, payload: __ENTITY_CLASS__Update) -> __ENTITY_CLASS__:
        async with self.uow:
            session = self.uow.session
            row = await __ENTITY___crud.get_or_raise(session, row_id)
            return await __ENTITY___crud.update(session, row, payload)

    async def delete(self, row_id: UUID) -> None:
        async with self.uow:
            session = self.uow.session
            row = await __ENTITY___crud.get_or_raise(session, row_id)
            await __ENTITY___crud.delete(session, row, soft=False)
