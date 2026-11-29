"""重试：只重试幂等操作，且不突破总预算（架构文档 §10.8）。"""

from __future__ import annotations

import asyncio
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TypeVar

T = TypeVar("T")


class RetryExhausted(RuntimeError):
    def __init__(self, attempts: int, last: BaseException) -> None:
        self.attempts = attempts
        self.last = last
        super().__init__(f"重试 {attempts} 次仍失败: {last!r}")


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    max_attempts: int = 3
    base_delay_s: float = 0.1
    max_delay_s: float = 2.0
    jitter_ratio: float = 0.2
    retry_on: tuple[type[BaseException], ...] = (TimeoutError, ConnectionError)

    def delay_for(self, attempt: int) -> float:
        raw = min(self.max_delay_s, self.base_delay_s * (2 ** (attempt - 1)))
        jitter = raw * self.jitter_ratio
        return float(max(0.0, raw + random.uniform(-jitter, jitter)))


async def retry_async[T](
    operation: Callable[[], Awaitable[T]],
    *,
    policy: RetryPolicy | None = None,
    idempotent: bool = True,
) -> T:
    """`idempotent=False` 时只执行一次——非幂等操作重试会制造重复副作用。"""
    resolved = policy or RetryPolicy()
    if not idempotent:
        return await operation()

    last: BaseException | None = None
    for attempt in range(1, resolved.max_attempts + 1):
        try:
            return await operation()
        except resolved.retry_on as exc:
            last = exc
            if attempt == resolved.max_attempts:
                break
            await asyncio.sleep(resolved.delay_for(attempt))
    assert last is not None
    raise RetryExhausted(resolved.max_attempts, last) from last


__all__ = ["RetryExhausted", "RetryPolicy", "retry_async"]
