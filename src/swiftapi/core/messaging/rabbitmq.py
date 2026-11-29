"""RabbitMQ 生产端：publisher confirms + 持久化消息。

消费端（队列声明、prefetch、DLX）需要真实 broker 验证，排在 P4.2；
在此之前 `subscribe()` 会显式报 NotImplementedError，而不是静默丢消息。
"""

from __future__ import annotations

import json
from typing import Any

from swiftapi.core.messaging.base import EventEnvelope


class RabbitMQBus:
    name = "rabbitmq"

    def __init__(self, url: str, *, exchange: str = "swiftapi.events") -> None:
        try:
            import aio_pika
        except ImportError as exc:  # pragma: no cover - 可选依赖
            raise RuntimeError(
                "messaging.backend=rabbitmq 需要安装 aio-pika：uv pip install 'swiftapi[rabbitmq]'"
            ) from exc
        self._aio_pika = aio_pika
        self.url = url
        self.exchange_name = exchange
        self._connection: Any = None
        self._channel: Any = None
        self._exchange: Any = None

    async def _ensure(self) -> Any:
        if self._exchange is None:
            self._connection = await self._aio_pika.connect_robust(self.url)
            self._channel = await self._connection.channel(publisher_confirms=True)
            self._exchange = await self._channel.declare_exchange(
                self.exchange_name,
                self._aio_pika.ExchangeType.TOPIC,
                durable=True,
            )
        return self._exchange

    async def publish(self, envelope: EventEnvelope) -> None:
        exchange = await self._ensure()
        message = self._aio_pika.Message(
            body=json.dumps(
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
            ).encode(),
            content_type="application/json",
            delivery_mode=self._aio_pika.DeliveryMode.PERSISTENT,
            message_id=str(envelope.event_id),
        )
        await exchange.publish(message, routing_key=envelope.event_type)

    async def subscribe(self, event_type: str, handler: object) -> None:
        raise NotImplementedError(
            "RabbitMQ 消费端需要真实 broker 验证（队列/DLX/prefetch），将在 P4.2 提供；"
            "当前请使用 redis_streams 或 inprocess"
        )

    async def close(self) -> None:
        if self._connection is not None:
            await self._connection.close()
            self._connection = None
            self._channel = None
            self._exchange = None


__all__ = ["RabbitMQBus"]
