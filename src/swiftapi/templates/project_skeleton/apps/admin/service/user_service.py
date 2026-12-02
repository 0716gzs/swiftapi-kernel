"""用户用例：事务边界、口令哈希、唯一性校验都在这一层。"""

from __future__ import annotations

from uuid import UUID

from swiftapi.core.db.unit_of_work import UnitOfWork
from swiftapi.core.errors.base import Conflict, PermissionDenied

from __PROJECT__.apps.admin.crud.crud_user import user_crud
from __PROJECT__.apps.admin.model.user import User
from __PROJECT__.apps.admin.schema.user import UserCreate, UserUpdate
from __PROJECT__.utils.security import hash_password


class UserService:
    def __init__(self, uow: UnitOfWork) -> None:
        self.uow = uow

    async def create(self, payload: UserCreate) -> User:
        async with self.uow:
            session = self.uow.session
            if await user_crud.exists(session, username=payload.username):
                raise Conflict(f"用户名已存在: {payload.username}")
            return await user_crud.create(
                session,
                {
                    "username": payload.username,
                    "hashed_password": hash_password(payload.password),
                    "nickname": payload.nickname,
                    "email": payload.email,
                    "is_superuser": payload.is_superuser,
                },
            )

    async def register_first_admin(self, payload: UserCreate) -> User:
        """首次初始化：表为空时才允许，注册出来就是超级管理员。"""
        async with self.uow:
            session = self.uow.session
            _, total = await user_crud.list(session, limit=1)
            if total > 0:
                raise PermissionDenied("系统已初始化，请用管理员账号创建用户")
            return await user_crud.create(
                session,
                {
                    "username": payload.username,
                    "hashed_password": hash_password(payload.password),
                    "nickname": payload.nickname,
                    "email": payload.email,
                    "is_superuser": True,
                },
            )

    async def list(
        self, *, limit: int = 20, offset: int = 0, keyword: str | None = None
    ) -> tuple[list[User], int]:
        async with self.uow:
            filters = {"username": keyword} if keyword else None
            return await user_crud.list(
                self.uow.session,
                filters=filters,
                order_by="username",
                limit=limit,
                offset=offset,
            )

    async def get(self, user_id: UUID) -> User:
        async with self.uow:
            return await user_crud.get_or_raise(self.uow.session, user_id)

    async def update(self, user_id: UUID, payload: UserUpdate) -> User:
        async with self.uow:
            session = self.uow.session
            user = await user_crud.get_or_raise(session, user_id)
            return await user_crud.update(session, user, payload)

    async def delete(self, user_id: UUID) -> None:
        async with self.uow:
            session = self.uow.session
            user = await user_crud.get_or_raise(session, user_id)
            await user_crud.delete(session, user, soft=False)
