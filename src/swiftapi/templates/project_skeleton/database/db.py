"""数据库薄封装：业务代码从这里拿事务，不直接碰 engine / sessionmaker。

一个用例一个事务，事务边界只在 service 层：

    from __PROJECT__.database.db import Uow

    async def create(self, payload: XxxCreate, uow: Uow) -> Xxx:
        async with uow:
            ...
"""

from __future__ import annotations

from typing import Annotated

from swiftapi.core.db.unit_of_work import UnitOfWork
from swiftapi.core.http import Depends

# 路由里声明依赖：`uow: Uow`
Uow = Annotated[UnitOfWork, Depends("uow")]

__all__ = ["UnitOfWork", "Uow"]
