"""用户数据访问：只拼查询，不做哈希、不做校验、不 commit。"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from swiftapi.db import CRUDBase

from __PROJECT__.apps.admin.model.user import User


class CRUDUser(CRUDBase[User]):
    async def get_by_username(self, session: AsyncSession, username: str) -> User | None:
        result = await session.execute(select(User).where(User.username == username))
        return result.scalar_one_or_none()


user_crud = CRUDUser(User)
