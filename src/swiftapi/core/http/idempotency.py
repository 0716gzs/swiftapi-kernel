"""HTTP 幂等：`Idempotency-Key` + 请求指纹 + 响应回放（架构文档 §10.4）。

语义：
- 同 key + 同请求体 → 回放首次响应（`Idempotent-Replayed: true`），不重复执行；
- 同 key + 不同请求体 → 409 `IDEMPOTENCY_KEY_REUSED`；
- 记录与业务写入**同一个事务**，不会出现"业务成功但没记住 key"。
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel as PydanticModel
from sqlalchemy import Index, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from swiftapi.core.db.types import JSONType, ShortText, TZDateTime, UUIDType
from swiftapi.core.errors.base import Conflict, InvalidArgument
from swiftapi.core.errors.codes import ErrorCode
from swiftapi.core.http.responses import JSONResponse, Response
from swiftapi.db import BaseModel

HEADER = "idempotency-key"
REPLAY_HEADER = "idempotent-replayed"
MAX_KEY_LENGTH = 128


class IdempotencyKey(BaseModel):
    __tablename__ = "idempotency_key"
    __module_schema__ = "platform"
    # 平台级表，但需要记录租户维度（允许跨租户清理/审计）
    __allow_tenant_column__ = True

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(UUIDType, index=True)
    key: Mapped[str] = mapped_column(ShortText(128))
    endpoint: Mapped[str] = mapped_column(ShortText(200))
    request_hash: Mapped[str] = mapped_column(ShortText(64))
    status_code: Mapped[int] = mapped_column()
    response_body: Mapped[dict[str, Any]] = mapped_column(JSONType)
    created_at: Mapped[datetime] = mapped_column(TZDateTime)

    __table_args__ = (
        Index("uq_idempotency_key_scope", "tenant_id", "key", "endpoint", unique=True),
    )


def hash_payload(payload: PydanticModel | dict[str, Any] | None) -> str:
    if payload is None:
        data: Any = {}
    elif isinstance(payload, PydanticModel):
        data = payload.model_dump(mode="json", exclude_unset=False)
    else:
        data = payload
    canonical = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _validate_key(key: str) -> None:
    if not key or len(key) > MAX_KEY_LENGTH:
        raise InvalidArgument(f"Idempotency-Key 长度必须在 1~{MAX_KEY_LENGTH} 之间")


async def load_replay(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    key: str,
    endpoint: str,
    request_hash: str,
) -> IdempotencyKey | None:
    _validate_key(key)
    record = (
        await session.execute(
            select(IdempotencyKey).where(
                IdempotencyKey.tenant_id == tenant_id,
                IdempotencyKey.key == key,
                IdempotencyKey.endpoint == endpoint,
            )
        )
    ).scalar_one_or_none()
    if record is None:
        return None
    if record.request_hash != request_hash:
        raise Conflict(
            "相同的 Idempotency-Key 却带着不同的请求体",
            code=ErrorCode.IDEMPOTENCY_KEY_REUSED,
        )
    return record


async def remember(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    key: str,
    endpoint: str,
    request_hash: str,
    status_code: int,
    body: dict[str, Any],
) -> None:
    from datetime import UTC, datetime

    _validate_key(key)
    session.add(
        IdempotencyKey(
            tenant_id=tenant_id,
            key=key,
            endpoint=endpoint,
            request_hash=request_hash,
            status_code=status_code,
            response_body=body,
            created_at=datetime.now(UTC),
        )
    )
    try:
        await session.flush()
    except IntegrityError as exc:
        # 并发同 key：另一个请求已写入 → 让调用方重试（重试会命中回放）
        raise Conflict(
            "同一 Idempotency-Key 正在处理，请稍后重试",
            code=ErrorCode.IDEMPOTENCY_IN_PROGRESS,
        ) from exc


def replay_response(record: IdempotencyKey) -> Response:
    return JSONResponse(
        record.response_body,
        status_code=record.status_code,
        headers={REPLAY_HEADER: "true"},
    )


__all__ = [
    "HEADER",
    "REPLAY_HEADER",
    "IdempotencyKey",
    "hash_payload",
    "load_replay",
    "remember",
    "replay_response",
]
