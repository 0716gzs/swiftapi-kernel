"""消费幂等：同一 (consumer, event_id) 只处理一次。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import func
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from swiftapi.core.db.types import ShortText, TZDateTime, UUIDType
from swiftapi.db import BaseModel


class ProcessedEvent(BaseModel):
    __tablename__ = "processed_event"
    __module_schema__ = "platform"

    event_id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True)
    consumer: Mapped[str] = mapped_column(ShortText(64), primary_key=True)
    processed_at: Mapped[datetime] = mapped_column(
        TZDateTime, server_default=func.now(), nullable=False
    )


async def mark_processed(session: AsyncSession, event_id: UUID, consumer: str) -> bool:
    """返回 True 表示"首次处理"；False 表示重复投递，应跳过。"""
    dialect = session.bind.dialect.name if session.bind is not None else "sqlite"
    values = {"event_id": event_id, "consumer": consumer, "processed_at": datetime.now(UTC)}

    if dialect == "sqlite":
        statement = (
            sqlite_insert(ProcessedEvent)
            .values(**values)
            .on_conflict_do_nothing(index_elements=["event_id", "consumer"])
        )
        result = cast(Any, await session.execute(statement))
        return bool(result.rowcount)
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as pg_insert

        pg_statement = (
            pg_insert(ProcessedEvent)
            .values(**values)
            .on_conflict_do_nothing(index_elements=["event_id", "consumer"])
        )
        result = cast(Any, await session.execute(pg_statement))
        return bool(result.rowcount)
    if dialect == "mysql":
        from sqlalchemy.dialects.mysql import insert as mysql_insert

        mysql_statement = mysql_insert(ProcessedEvent).values(**values).prefix_with("IGNORE")
        result = cast(Any, await session.execute(mysql_statement))
        return bool(result.rowcount)
    raise NotImplementedError(f"未知方言: {dialect}")


__all__ = ["ProcessedEvent", "mark_processed"]
