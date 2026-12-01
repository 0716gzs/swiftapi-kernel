"""后台审计：所有写操作留 before/after diff（架构文档 §22.7）。"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from enum import Enum
from typing import Any
from uuid import UUID

from sqlalchemy import Index, Integer, func, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from swiftapi.core.db.types import JSONType, ShortText, TZDateTime, UUIDType
from swiftapi.core.observability.logging import get_logger
from swiftapi.db import BaseModel

logger = get_logger("swiftapi.audit")
GENESIS = "0" * 64


class AdminAudit(BaseModel):
    __tablename__ = "admin_audit"
    __module_schema__ = "platform"

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True)
    actor_id: Mapped[str] = mapped_column(ShortText(64), index=True)
    action: Mapped[str] = mapped_column(ShortText(32))
    model: Mapped[str] = mapped_column(ShortText(64), index=True)
    object_id: Mapped[str] = mapped_column(ShortText(64))
    changes: Mapped[dict[str, Any]] = mapped_column(JSONType)
    trace_id: Mapped[str | None] = mapped_column(ShortText(64), default=None)
    # 哈希链：篡改/删除任意一行都会断链（DBA 改库也能被发现）
    seq: Mapped[int] = mapped_column(Integer, default=0, index=True)
    prev_hash: Mapped[str] = mapped_column(ShortText(64), default=GENESIS)
    hash: Mapped[str] = mapped_column(ShortText(64), default="")
    created_at: Mapped[datetime] = mapped_column(
        TZDateTime, server_default=func.now(), nullable=False
    )

    # 并发写也不能出现重号：唯一索引 + record() 的 savepoint 重试
    __table_args__ = (Index("uq_admin_audit_seq", "seq", unique=True),)


def _jsonable(value: Any) -> Any:
    """把 diff 值收敛成 JSON 可序列化类型（UUID/时间/枚举/Decimal 等）。"""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (UUID, datetime, date, time, Decimal)):
        return str(value)
    if isinstance(value, Enum):
        return _jsonable(value.value)
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_jsonable(item) for item in value]
    if isinstance(value, bytes):
        return value.hex()
    return str(value)


def diff_changes(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    changes: dict[str, Any] = {}
    for key, new_value in after.items():
        old_value = before.get(key)
        if str(old_value) != str(new_value):
            changes[key] = {"before": _jsonable(old_value), "after": _jsonable(new_value)}
    return changes


def _digest(prev_hash: str, payload: dict[str, Any]) -> str:
    canonical = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str
    )
    return hashlib.sha256((prev_hash + canonical).encode()).hexdigest()


async def last_hash(session: AsyncSession) -> str:
    stmt = select(AdminAudit.hash).order_by(AdminAudit.seq.desc()).limit(1)
    value = (await session.execute(stmt)).scalar_one_or_none()
    return value or GENESIS


async def _next_seq(session: AsyncSession) -> int:
    value = (await session.execute(select(func.max(AdminAudit.seq)))).scalar()
    return int(value or 0) + 1


async def record(
    session: AsyncSession,
    *,
    actor_id: str,
    action: str,
    model: str,
    object_id: str,
    changes: dict[str, Any],
    trace_id: str | None = None,
) -> None:
    from uuid import uuid4

    entry_id = uuid4()
    prev = ""
    next_seq = 0
    payload: dict[str, Any] = {}
    digest = ""
    for attempt in range(5):
        try:
            # savepoint：撞唯一索引时只回滚这一次插入，不污染外层事务
            async with session.begin_nested():
                prev = await last_hash(session)
                next_seq = await _next_seq(session)
                payload = {
                    "id": str(entry_id),
                    "actor_id": actor_id,
                    "action": action,
                    "model": model,
                    "object_id": object_id,
                    "changes": changes,
                    "trace_id": trace_id,
                    "seq": next_seq,
                }
                digest = _digest(prev, payload)
                session.add(
                    AdminAudit(
                        id=entry_id,
                        actor_id=actor_id,
                        action=action,
                        model=model,
                        object_id=object_id,
                        changes=changes,
                        trace_id=trace_id,
                        seq=next_seq,
                        prev_hash=prev,
                        hash=digest,
                    )
                )
                await session.flush()
            break
        except IntegrityError:
            if attempt == 4:
                raise
            continue
        except OperationalError:
            # SQLite 并发写会报 "database is locked"，此时事务状态不可靠：
            # 直接上抛，由请求级重试处理（生产用 PG，不会走到这里）
            raise

    # 同时写一条结构化日志：外部日志管道是"防 DBA 改库"的唯一边界
    logger.info("audit.write", **payload, prev_hash=prev, hash=digest)


@dataclass(frozen=True, slots=True)
class ChainVerification:
    ok: bool
    checked: int
    broken_at: str | None = None
    reason: str = ""


async def verify_chain(session: AsyncSession) -> ChainVerification:
    """逐行重算哈希链；任何改动/删除都会让 `prev_hash` 对不上。"""
    stmt = select(AdminAudit).order_by(AdminAudit.seq.asc())
    rows = list((await session.execute(stmt)).scalars())

    prev = GENESIS
    last_seq = 0
    for index, row in enumerate(rows):
        if row.seq <= last_seq:
            return ChainVerification(False, index + 1, str(row.id), "seq 非单调递增（可能重号）")
        payload = {
            "id": str(row.id),
            "actor_id": row.actor_id,
            "action": row.action,
            "model": row.model,
            "object_id": row.object_id,
            "changes": row.changes,
            "trace_id": row.trace_id,
            "seq": row.seq,
        }
        if row.prev_hash != prev:
            return ChainVerification(False, index + 1, str(row.id), "prev_hash 与上一行不连续")
        if row.hash != _digest(prev, payload):
            return ChainVerification(False, index + 1, str(row.id), "内容与 hash 不匹配")
        prev = row.hash
        last_seq = row.seq

    return ChainVerification(True, len(rows))


__all__ = [
    "GENESIS",
    "AdminAudit",
    "ChainVerification",
    "diff_changes",
    "last_hash",
    "record",
    "verify_chain",
]
