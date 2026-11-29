"""用户用例：事务边界、授权、哈希都在这一层。

密码哈希：P2 用标准库 PBKDF2（无额外依赖）；P4 接认证时替换为 argon2id，
哈希串自带算法前缀，可平滑迁移。
"""

from __future__ import annotations

import hashlib
import secrets
from uuid import UUID

from swiftapi.core.db.unit_of_work import UnitOfWork
from swiftapi.core.errors.base import PermissionDenied
from swiftapi.core.security.principal import Principal
from swiftapi.db import CRUDBase
from swiftapi.modules.users.crud.user import CRUDUser
from swiftapi.modules.users.errors import UserEmailTaken, UserNotFound
from swiftapi.modules.users.model.user import User
from swiftapi.modules.users.schema.user import UserCreate, UserUpdate

USERS = CRUDUser(User)


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 120_000)
    return f"pbkdf2_sha256$120000${salt}${digest.hex()}"


class UserService:
    def __init__(self, uow: UnitOfWork) -> None:
        self.uow = uow
        self.crud: CRUDBase[User] = USERS

    async def create(self, payload: UserCreate, *, tenant_id: UUID, principal: Principal) -> User:
        if not principal.can("users:write"):
            raise PermissionDenied("缺少权限: users:write")
        async with self.uow:
            existing = await USERS.get_by_email(self.uow.session, payload.email, tenant_id=tenant_id)
            if existing is not None:
                raise UserEmailTaken(payload.email)
            user = await self.crud.create(
                self.uow.session,
                {
                    "email": payload.email,
                    "display_name": payload.display_name,
                    "password_hash": hash_password(payload.password),
                },
                tenant_id=tenant_id,
            )
        return user

    async def list(
        self,
        *,
        tenant_id: UUID,
        principal: Principal,
        limit: int = 20,
        offset: int = 0,
        status: str | None = None,
    ) -> tuple[list[User], int]:
        if not principal.can("users:read"):
            raise PermissionDenied("缺少权限: users:read")
        async with self.uow:
            filters = {"status": status} if status else None
            return await self.crud.list(
                self.uow.session,
                tenant_id=tenant_id,
                filters=filters,
                order_by="-created_at",
                limit=limit,
                offset=offset,
            )

    async def get(self, user_id: UUID, *, tenant_id: UUID, principal: Principal) -> User:
        if not principal.can("users:read"):
            raise PermissionDenied("缺少权限: users:read")
        async with self.uow:
            user = await self.crud.get(self.uow.session, user_id, tenant_id=tenant_id)
        if user is None:
            raise UserNotFound(user_id)
        return user

    async def update(
        self, user_id: UUID, payload: UserUpdate, *, tenant_id: UUID, principal: Principal
    ) -> User:
        if not principal.can("users:write"):
            raise PermissionDenied("缺少权限: users:write")
        async with self.uow:
            user = await self.crud.get(self.uow.session, user_id, tenant_id=tenant_id)
            if user is None:
                raise UserNotFound(user_id)
            await self.crud.update(self.uow.session, user, payload)
            user.version += 1
        return user

    async def delete(self, user_id: UUID, *, tenant_id: UUID, principal: Principal) -> None:
        if not principal.can("users:write"):
            raise PermissionDenied("缺少权限: users:write")
        async with self.uow:
            user = await self.crud.get(self.uow.session, user_id, tenant_id=tenant_id)
            if user is None:
                raise UserNotFound(user_id)
            await self.crud.delete(self.uow.session, user)


__all__ = ["UserService", "hash_password"]
