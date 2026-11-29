"""用户数据访问：只拼查询，不含业务规则。"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from swiftapi.db import CRUDBase
from swiftapi.modules.users.model.user import User


class CRUDUser(CRUDBase[User]):
    async def get_by_email(
        self, session: AsyncSession, email: str, *, tenant_id: UUID
    ) -> User | None:
        stmt = select(User).where(User.email == email, User.deleted_at.is_(None))
        stmt = self._scoped(stmt, tenant_id)
        return (await session.execute(stmt)).scalar_one_or_none()


__all__ = ["CRUDUser"]
