"""会话辅助：只读会话与"写后读主库"标记。

`read()` 返回副本会话（未配置副本时回落主库）；写后 1s 内的读由调用方用
`primary=True` 强制走主库，避免复制延迟导致"写完读不到"。
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager

from sqlalchemy.ext.asyncio import AsyncSession

from swiftapi.core.db.engine import Database

_READ_YOUR_WRITES_TTL_S = 1.0
_recent_writes: dict[str, float] = {}


def mark_write(key: str) -> None:
    """写操作成功后调用，标记该主体在 1s 内需要读主库。"""
    _recent_writes[key] = time.monotonic()


def needs_primary(key: str) -> bool:
    written_at = _recent_writes.get(key)
    if written_at is None:
        return False
    if time.monotonic() - written_at > _READ_YOUR_WRITES_TTL_S:
        _recent_writes.pop(key, None)
        return False
    return True


async def read_session(database: Database, *, key: str | None = None) -> AsyncIterator[AsyncSession]:
    use_primary = key is None or needs_primary(key)
    engine = database.engine if use_primary else database.read_engine()
    factory = database.session_factory
    session = factory(bind=engine)
    try:
        yield session
    finally:
        await session.close()


@contextmanager
def write_guard(key: str) -> Iterator[None]:
    """写入成功后自动标记 read-your-writes。"""
    yield
    mark_write(key)


__all__ = ["mark_write", "needs_primary", "read_session", "write_guard"]
