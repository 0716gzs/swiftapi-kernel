"""Outbox 中继：轮询 → 投递 → 标记；失败退避，超过上限转死信。

顺序性：同一 aggregate 依赖 `ORDER BY created_at, id` + 单实例中继。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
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
    ) -> None:
        self.session_factory = session_factory
        self.bus = bus
        self.max_attempts = max_attempts
        self.batch_size = batch_size
        self.base_delay_s = base_delay_s

    async def run_once(self, *, now: datetime | None = None) -> RelayResult:
        moment = now or datetime.now(UTC)
        compare_at = moment  # 时区归一化由 UTCDateTime 负责
        published = failed = dead = 0

        async with self.session_factory() as session:
            rows = (
                await session.execute(
                    select(OutboxMessage)
                    .where(
                        OutboxMessage.status == PENDING,
                        OutboxMessage.next_retry_at <= compare_at,
                    )
                    .order_by(OutboxMessage.created_at, OutboxMessage.id)
                    .limit(self.batch_size)
                )
            ).scalars().all()

            for row in rows:
                envelope = _to_envelope(row)
                try:
                    await self.bus.publish(envelope)
                except Exception:
                    row.attempts += 1
                    if row.attempts >= self.max_attempts:
                        row.status = DEAD
                        dead += 1
                    else:
                        row.next_retry_at = moment + timedelta(
                            seconds=self.base_delay_s * (2 ** (row.attempts - 1))
                        )
                        failed += 1
                else:
                    row.status = PUBLISHED
                    row.published_at = moment
                    published += 1
            await session.commit()

        return RelayResult(published=published, failed=failed, dead=dead)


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
