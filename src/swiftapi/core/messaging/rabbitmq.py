"""RabbitMQ 后端：生产端（confirms + 持久化）+ 消费端（prefetch + DLX）。

可靠性约定：
- 队列 durable + 消息 PERSISTENT + publisher confirms；
- 消费失败 `nack(requeue=False)` → 死信交换机（不无限重试打爆队列）；
- 顺序性：同一 routing key 落同一队列，单消费者内有序。
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any
from uuid import UUID

from swiftapi.core.messaging.base import EventEnvelope

Handler = Callable[[EventEnvelope], Awaitable[None]]


class RabbitMQBus:
    name = "rabbitmq"

    def __init__(
        self,
        url: str,
        *,
        exchange: str = "swiftapi.events",
        dead_letter_exchange: str = "swiftapi.dlx",
        prefetch: int = 10,
    ) -> None:
        try:
            import aio_pika
        except ImportError as exc:  # pragma: no cover - 可选依赖
            raise RuntimeError(
                "messaging.backend=rabbitmq 需要安装 aio-pika：uv pip install 'swiftapi[rabbitmq]'"
            ) from exc
        self._aio_pika = aio_pika
        self.url = url
        self.exchange_name = exchange
        self.dlx_name = dead_letter_exchange
        self.prefetch = prefetch
        self._connection: Any = None
        self._channel: Any = None
        self._exchange: Any = None
        self._dlx: Any = None
        self._main_queue: Any = None
        self._handlers: dict[str, list[Handler]] = {}

    # ---------------- 连接与拓扑 ----------------

    async def _ensure(self) -> None:
        if self._exchange is not None:
            return
        self._connection = await self._aio_pika.connect_robust(self.url)
        self._channel = await self._connection.channel(publisher_confirms=True)
        await self._channel.set_qos(prefetch_count=self.prefetch)
        self._exchange = await self._channel.declare_exchange(
            self.exchange_name, self._aio_pika.ExchangeType.TOPIC, durable=True
        )
        self._dlx = await self._channel.declare_exchange(
            self.dlx_name, self._aio_pika.ExchangeType.DIRECT, durable=True
        )
        dead_queue = await self._channel.declare_queue("swiftapi.dead", durable=True)
        await dead_queue.bind(self._dlx, routing_key="dead")
        self._main_queue = await self._channel.declare_queue(
            f"{self.exchange_name}",
            durable=True,
            arguments={
                "x-dead-letter-exchange": self.dlx_name,
                "x-dead-letter-routing-key": "dead",
            },
        )
        await self._main_queue.bind(self._exchange, routing_key="#")

    async def _queue(self) -> Any:
        """主队列绑定 `#`：**先发布、后启动消费者**也不会丢消息（topic 交换机不存离线消息）。

        `group` 参数只用于消费者标签，不再参与队列命名——
        否则每个 group 一个新队列，早于消费者发布的消息会被交换机直接丢弃。
        """
        await self._ensure()
        return self._main_queue

    # ---------------- 生产 ----------------

    async def publish(self, envelope: EventEnvelope) -> None:
        await self._ensure()
        message = self._aio_pika.Message(
            body=_encode(envelope),
            content_type="application/json",
            delivery_mode=self._aio_pika.DeliveryMode.PERSISTENT,
            message_id=str(envelope.event_id),
        )
        await self._exchange.publish(message, routing_key=envelope.event_type)

    # ---------------- 消费 ----------------

    def subscribe(self, event_type: str, handler: Handler) -> None:
        self._handlers.setdefault(event_type, []).append(handler)

    async def run_once(self, *, group: str = "swiftapi", timeout_s: float = 1.0) -> int:
        """取一条 → 分发 → ack；处理失败 nack(requeue=False) 进死信。

        注意：aio-pika 在队列为空时抛 `QueueEmpty`（而不是返回 None），
        这里统一翻译成"没有消息"。
        """
        queue = await self._queue()
        try:
            message = await queue.get(no_ack=False, timeout=timeout_s)
        except Exception as exc:  # QueueEmpty 在不同版本里是不同类
            if type(exc).__name__ == "QueueEmpty":
                return 0
            raise
        if message is None:
            return 0
        await self._dispatch(message)
        return 1

    async def start(self, *, group: str = "swiftapi") -> None:
        queue = await self._queue()
        async with queue.iterator() as iterator:
            async for message in iterator:
                await self._dispatch(message)

    async def _dispatch(self, message: Any) -> None:
        envelope = _decode(message.body)
        try:
            for handler in self._handlers.get(envelope.event_type, ()):
                await handler(envelope)
        except Exception:
            await message.nack(requeue=False)
            raise
        await message.ack()

    async def dead_letter_count(self) -> int:
        await self._ensure()
        queue = await self._channel.declare_queue("swiftapi.dead", durable=True)
        declared = await queue.declare()
        return int(declared.message_count)

    async def purge(self) -> None:
        """测试辅助：清空业务队列与死信队列。"""
        await self._ensure()
        for queue in (self._main_queue, await self._channel.declare_queue("swiftapi.dead", durable=True)):
            await queue.purge()

    async def close(self) -> None:
        if self._connection is not None:
            await self._connection.close()
            self._connection = None
            self._channel = None
            self._exchange = None
            self._dlx = None


def _encode(envelope: EventEnvelope) -> bytes:
    return json.dumps(
        {
            "event_id": str(envelope.event_id),
            "event_type": envelope.event_type,
            "event_version": envelope.event_version,
            "occurred_at": envelope.occurred_at.isoformat(),
            "trace_id": envelope.trace_id,
            "tenant_id": str(envelope.tenant_id) if envelope.tenant_id else None,
            "payload": envelope.payload,
        },
        ensure_ascii=False,
    ).encode()


def _decode(body: bytes) -> EventEnvelope:
    data = json.loads(body)
    return EventEnvelope(
        event_id=UUID(data["event_id"]),
        event_type=data["event_type"],
        event_version=int(data["event_version"]),
        occurred_at=datetime.fromisoformat(data["occurred_at"]),
        trace_id=data.get("trace_id"),
        tenant_id=UUID(data["tenant_id"]) if data.get("tenant_id") else None,
        payload=data.get("payload") or {},
    )


__all__ = ["RabbitMQBus"]
