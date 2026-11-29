"""按配置选消息总线：工厂是唯一的"选实现"入口。"""

from __future__ import annotations

from swiftapi.config.settings import MessagingBackend, Settings
from swiftapi.core.messaging.base import MessageBus
from swiftapi.core.messaging.inprocess import InProcessBus


def create_bus(settings: Settings) -> MessageBus:
    if not settings.messaging.enabled:
        return InProcessBus()
    backend = settings.messaging.backend
    if backend is MessagingBackend.INPROCESS:
        return InProcessBus()
    if backend is MessagingBackend.REDIS_STREAMS:
        from swiftapi.core.messaging.streams import RedisStreamsBus

        url = settings.messaging.url or settings.cache.url
        assert url is not None  # 启动校验已保证
        return RedisStreamsBus(url.get_secret_value())
    if backend is MessagingBackend.RABBITMQ:
        from swiftapi.core.messaging.rabbitmq import RabbitMQBus

        assert settings.messaging.url is not None
        return RabbitMQBus(settings.messaging.url.get_secret_value())
    return InProcessBus()


__all__ = ["create_bus"]
