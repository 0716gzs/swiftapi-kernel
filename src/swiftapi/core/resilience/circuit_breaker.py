"""熔断器：滑动窗口 + 半开探测（架构文档 §10.8）。"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Awaitable, Callable
from enum import StrEnum


class CircuitState(StrEnum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class CircuitOpenError(RuntimeError):
    """熔断中：快速失败，不要排队。"""


class CircuitBreaker:
    def __init__(
        self,
        *,
        name: str = "default",
        window: int = 20,
        failure_threshold: float = 0.5,
        min_calls: int = 5,
        recovery_time_s: float = 10.0,
        half_open_max: int = 3,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.name = name
        self.window = window
        self.failure_threshold = failure_threshold
        self.min_calls = min_calls
        self.recovery_time_s = recovery_time_s
        self.half_open_max = half_open_max
        self._clock = clock
        self._results: deque[bool] = deque(maxlen=window)
        self._state = CircuitState.CLOSED
        self._opened_at = 0.0
        self._half_open_calls = 0
        self._probe_successes = 0

    @property
    def state(self) -> CircuitState:
        if (
            self._state is CircuitState.OPEN
            and self._clock() - self._opened_at >= self.recovery_time_s
        ):
            self._state = CircuitState.HALF_OPEN
            self._half_open_calls = 0
            self._probe_successes = 0
        return self._state

    def _open(self) -> None:
        self._state = CircuitState.OPEN
        self._opened_at = self._clock()

    async def call[T](self, operation: Callable[[], Awaitable[T]]) -> T:
        state = self.state
        if state is CircuitState.OPEN:
            raise CircuitOpenError(f"熔断打开: {self.name}")
        if state is CircuitState.HALF_OPEN:
            if self._half_open_calls >= self.half_open_max:
                raise CircuitOpenError(f"半开探测已达上限: {self.name}")
            self._half_open_calls += 1

        try:
            result = await operation()
        except Exception:
            self._record(False)
            raise
        self._record(True)
        return result

    def _record(self, success: bool) -> None:
        if self._state is CircuitState.HALF_OPEN:
            if success:
                self._probe_successes += 1
                if self._probe_successes >= self.half_open_max:
                    self._state = CircuitState.CLOSED
                    self._results.clear()
            else:
                self._open()
            return

        self._results.append(success)
        if len(self._results) < self.min_calls:
            return
        failures = sum(1 for item in self._results if not item)
        if failures / len(self._results) >= self.failure_threshold:
            self._open()


__all__ = ["CircuitBreaker", "CircuitOpenError", "CircuitState"]
