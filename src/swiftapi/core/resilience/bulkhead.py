"""舱壁：限制单依赖的并发数，避免一个下游拖垮整个服务。"""

from __future__ import annotations

import asyncio
from types import TracebackType
from typing import Self


class BulkheadFull(RuntimeError):
    """并发与排队都满：快速失败（503），不要无限排队。"""


class Bulkhead:
    def __init__(self, *, name: str = "default", limit: int = 50, max_waiting: int = 100) -> None:
        self.name = name
        self.limit = limit
        self.max_waiting = max_waiting
        self._semaphore = asyncio.Semaphore(limit)
        self._waiting = 0

    @property
    def active(self) -> int:
        return self.limit - self._semaphore._value

    @property
    def waiting(self) -> int:
        return self._waiting

    async def __aenter__(self) -> Self:
        # 只有"已满且排队位也用尽"才拒绝；未满时直接进入
        if self._semaphore.locked() and self._waiting >= self.max_waiting:
            raise BulkheadFull(f"舱壁已满: {self.name}")
        self._waiting += 1
        try:
            await self._semaphore.acquire()
        finally:
            self._waiting -= 1
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._semaphore.release()


__all__ = ["Bulkhead", "BulkheadFull"]
