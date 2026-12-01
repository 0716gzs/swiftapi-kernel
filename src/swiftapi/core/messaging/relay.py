"""Outbox 中继：轮询 → 投递 → 标记；失败退避，超过上限转死信。

顺序性：同一 aggregate 依赖 `ORDER BY created_at, id` + 单实例中继。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from swiftapi.core.messaging.base import EventEnvelope, MessageBus
from swiftapi.core.messaging.outbox import DEAD, PENDING, PUBLISHED, OutboxMessage


@dataclass(frozen=True, slots=True)
class RelayResult:
    published: int
    failed: int
    dead: int


class OutboxRelay:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        bus: MessageBus,
        *,
        max_attempts: int = 12,
        batch_size: int = 100,
        base_delay_s: float = 1.0,
        lease_s: float = 60.0,
    ) -> None:
        self.session_factory = session_factory
        self.bus = bus
        self.max_attempts = max_attempts
        self.batch_size = batch_size
        self.base_delay_s = base_delay_s
        # 租约：claim 后 next_retry_at 推到 now+lease_s。进程崩溃时最多等一个租约，
        # 不会永久卡住；正常投递成功会立即标记 published。
        self.lease_s = lease_s

    async def run_once(self, *, now: datetime | None = None) -> RelayResult:
        moment = now or datetime.now(UTC)
        compare_at = moment  # 时区归一化由 UTCDateTime 负责
        published = failed = dead = 0

        async with self.session_factory() as session:
            statement = (
                select(OutboxMessage)
                .where(
                    OutboxMessage.status == PENDING,
                    OutboxMessage.next_retry_at <= compare_at,
                )
                .order_by(OutboxMessage.created_at, OutboxMessage.id)
                .limit(self.batch_size)
            )
            # PG / MySQL：锁住本批行，其它副本直接跳过（不排队等锁）。
            # SQLite 不支持 SKIP LOCKED，靠下面的 CAS 租约保证同一行只被 claim 一次。
            dialect = session.bind.dialect.name if session.bind is not None else "sqlite"
            if dialect in {"postgresql", "mysql"}:
                statement = statement.with_for_update(skip_locked=True)

            rows = (await session.execute(statement)).scalars().all()
            claimed: list[OutboxMessage] = []
            for row in rows:
                result = await session.execute(
                    update(OutboxMessage)
                    .where(
                        OutboxMessage.id == row.id,
                        OutboxMessage.status == PENDING,
                        OutboxMessage.next_retry_at <= compare_at,
                    )
                    .values(next_retry_at=moment + timedelta(seconds=self.lease_s))
                )
                if cast(CursorResult[Any], result).rowcount:
                    claimed.append(row)
            # 先提交 claim：进程崩溃后其它副本等一个租约即可接手，
            # 不会出现"锁一直挂在未提交事务里"。
            await session.commit()

        for row in claimed:
            envelope = _to_envelope(row)
            try:
                await self.bus.publish(envelope)
            except Exception:
                attempts = row.attempts + 1
                if attempts >= self.max_attempts:
                    await self._finish(row.id, status=DEAD, attempts=attempts, when=moment)
                    dead += 1
                else:
                    retry_at = moment + timedelta(
                        seconds=self.base_delay_s * (2 ** (attempts - 1))
                    )
                    await self._finish(
                        row.id, status=PENDING, attempts=attempts, when=retry_at
                    )
                    failed += 1
            else:
                await self._finish(
                    row.id, status=PUBLISHED, attempts=row.attempts, when=moment, published=True
                )
                published += 1

        return RelayResult(published=published, failed=failed, dead=dead)

    async def _finish(
        self,
        message_id: uuid.UUID,
        *,
        status: str,
        attempts: int,
        when: datetime,
        published: bool = False,
    ) -> None:
        async with self.session_factory() as session:
            values: dict[str, object] = {
                "status": status,
                "attempts": attempts,
                "next_retry_at": when,
            }
            if published:
                values["published_at"] = when
            await session.execute(
                update(OutboxMessage).where(OutboxMessage.id == message_id).values(**values)
            )
            await session.commit()


def _to_envelope(row: OutboxMessage) -> EventEnvelope:
    payload = dict(row.payload)
    trace_id = payload.pop("_trace_id", None)
    tenant_raw = payload.pop("_tenant_id", None)

    return EventEnvelope(
        event_id=row.id,
        event_type=row.event_type,
        event_version=row.event_version,
        occurred_at=row.created_at,
        trace_id=trace_id,
        tenant_id=uuid.UUID(tenant_raw) if tenant_raw else None,
        payload=payload,
    )


__all__ = ["OutboxRelay", "RelayResult"]
