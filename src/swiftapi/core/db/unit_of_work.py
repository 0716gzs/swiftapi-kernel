"""工作单元：一次用例一个事务（架构文档 §10.5）。

语义：
- 最外层 `async with uow:` 开启事务，正常退出 commit，异常 rollback；
- 嵌套进入不单独提交（复用外层事务），避免"用例中途提交"导致的半个事务；
- `uow.session` 是唯一入口，repository/crud 不持有提交权。
"""

from __future__ import annotations

from types import TracebackType
from typing import Self

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


class UnitOfWork:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._factory = session_factory
        self._session: AsyncSession | None = None
        self._depth = 0

    @property
    def session(self) -> AsyncSession:
        if self._session is None:
            raise RuntimeError("UnitOfWork 未进入：请使用 `async with uow:`")
        return self._session

    @property
    def active(self) -> bool:
        return self._session is not None

    async def __aenter__(self) -> Self:
        self._depth += 1
        if self._session is None:
            self._session = self._factory()
            await self._session.begin()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        assert self._session is not None
        self._depth -= 1
        if self._depth > 0:
            # 嵌套：不提交也不回滚，交给最外层决定（避免内层吞掉异常导致的半提交）
            return
        try:
            if exc_type is not None:
                await self._session.rollback()
            else:
                await self._session.commit()
        finally:
            await self._session.close()
            self._session = None
