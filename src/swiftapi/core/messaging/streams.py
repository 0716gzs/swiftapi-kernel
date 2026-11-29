"""Redis Streams 消息总线：消费组 + ACK + 超时重领（架构文档 §17.6）。

语义：**至少一次投递**。消费端必须用 `mark_processed` 去重；
未 ACK 的消息留在 pending 列表，由 `claim_stale()` 重新投递。
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any
from uuid import UUID

from swiftapi.core.messaging.base import EventEnvelope

Handler = Callable[[EventEnvelope], Awaitable[None]]


def _encode(envelope: EventEnvelope) -> dict[str, str]:
    return {
        "event_id": str(envelope.event_id),
        "event_type": envelope.event_type,
        "event_version": str(envelope.event_version),
        "occurred_at": envelope.occurred_at.isoformat(),
        "trace_id": envelope.trace_id or "",
        "tenant_id": str(envelope.tenant_id) if envelope.tenant_id else "",
        "payload": json.dumps(envelope.payload, ensure_ascii=False),
    }


def _decode(fields: dict[str, str]) -> EventEnvelope:
    return EventEnvelope(
        event_id=UUID(fields["event_id"]),
        event_type=fields["event_type"],
        event_version=int(fields["event_version"]),
        occurred_at=datetime.fromisoformat(fields["occurred_at"]),
        trace_id=fields["trace_id"] or None,
        tenant_id=UUID(fields["tenant_id"]) if fields["tenant_id"] else None,
        payload=json.loads(fields["payload"] or "{}"),
    )


class RedisStreamsBus:
    """生产端 + 消费端共用一条连接（各自可独立实例化）。"""

    name = "redis_streams"

    def __init__(
        self,
        url: str,
        *,
        stream: str = "swiftapi:events",
        group: str = "swiftapi",
        consumer: str = "worker-1",
        max_len: int = 100_000,
    ) -> None:
        try:
            from redis.asyncio import Redis
        except ImportError as exc:  # pragma: no cover - 可选依赖
            raise RuntimeError(
                "messaging.backend=redis_streams 需要安装 redis：uv pip install 'swiftapi[cache]'"
            ) from exc
        self._client: Any = Redis.from_url(url, decode_responses=True)
        self.stream = stream
        self.group = group
        self.consumer = consumer
        self.max_len = max_len
        self._handlers: dict[str, list[Handler]] = {}

    # ---------------- 生产 ----------------

    async def publish(self, envelope: EventEnvelope) -> None:
        await self._client.xadd(
            self.stream,
            _encode(envelope),
            maxlen=self.max_len,
            approximate=True,
        )

    # ---------------- 消费 ----------------

    def subscribe(self, event_type: str, handler: Handler) -> None:
        self._handlers.setdefault(event_type, []).append(handler)

    async def ensure_group(self) -> None:
        try:
            await self._client.xgroup_create(self.stream, self.group, id="0", mkstream=True)
        except Exception as exc:  # BUSYGROUP：组已存在
            if "BUSYGROUP" not in str(exc):
                raise

    async def run_once(self, *, count: int = 10) -> int:
        """读一批 → 分发 → ACK。处理失败则留在 pending（下次 claim）。"""
        await self.ensure_group()
        response = await self._client.xreadgroup(
            self.group, self.consumer, {self.stream: ">"}, count=count
        )
        processed = 0
        for _stream, messages in response or []:
            for message_id, fields in messages:
                envelope = _decode(fields)
                for handler in self._handlers.get(envelope.event_type, ()):
                    await handler(envelope)
                await self._client.xack(self.stream, self.group, message_id)
                processed += 1
        return processed

    async def claim_stale(self, *, min_idle_ms: int = 30_000, count: int = 10) -> int:
        """把超时未 ACK 的消息重新分给当前消费者（失败重投）。"""
        pending = await self._client.xpending_range(
            self.stream, self.group, min="-", max="+", count=count
        )
        stale = [
            item["message_id"]
            for item in pending
            if min_idle_ms <= 0 or item.get("time_since_delivered", 0) >= min_idle_ms
        ]
        if not stale:
            return 0
        claimed = await self._client.xclaim(
            self.stream, self.group, self.consumer, min_idle_time=min_idle_ms, message_ids=stale
        )
        processed = 0
        for message_id, fields in claimed:
            envelope = _decode(fields)
            for handler in self._handlers.get(envelope.event_type, ()):
                await handler(envelope)
            await self._client.xack(self.stream, self.group, message_id)
            processed += 1
        return processed

    async def close(self) -> None:
        await self._client.aclose()

    async def reset(self) -> None:
        """测试辅助：清空流与消费组（生产不要调用）。"""
        await self._client.delete(self.stream)


__all__ = ["RedisStreamsBus"]
