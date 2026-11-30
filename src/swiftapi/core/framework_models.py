"""内核自带表：outbox / processed_event / admin_audit / admin_user / idempotency_key / login_throttle。

迁移生成时必须一并纳入——否则 `emit()` 会报 `no such table: outbox`
（cleanroom 验证发现的第三个 P0）。注意这里**不包含**示例模块 users。
"""

from __future__ import annotations

from swiftapi.core.admin.accounts import AdminUser, LoginThrottle
from swiftapi.core.admin.audit import AdminAudit
from swiftapi.core.http.idempotency import IdempotencyKey
from swiftapi.core.messaging.idempotency import ProcessedEvent
from swiftapi.core.messaging.outbox import OutboxMessage

__all__ = [
    "AdminAudit",
    "AdminUser",
    "IdempotencyKey",
    "LoginThrottle",
    "OutboxMessage",
    "ProcessedEvent",
]
