"""存活/就绪探针的检查注册表。

约定（架构文档 §26）：
- `/livez` 只看进程是否能响应，**不查依赖**（否则 DB 抖动会导致 K8s 重启雪崩）；
- `/readyz` 检查依赖，带超时与结果缓存，失败只摘流量不重启。
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

HealthCheck = Callable[[], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class CheckResult:
    name: str
    healthy: bool
    latency_ms: float
    detail: str | None = None


class HealthRegistry:
    def __init__(self, *, timeout_s: float = 1.0, cache_ttl_s: float = 5.0) -> None:
        self._checks: dict[str, HealthCheck] = {}
        self._timeout_s = timeout_s
        self._cache_ttl_s = cache_ttl_s
        self._cached_at: float = 0.0
        self._cached: tuple[CheckResult, ...] = ()

    def register(self, name: str, check: HealthCheck) -> None:
        self._checks[name] = check

    @property
    def checks(self) -> tuple[str, ...]:
        return tuple(self._checks)

    async def run(self, *, use_cache: bool = True) -> tuple[CheckResult, ...]:
        now = time.monotonic()
        if use_cache and self._cached and now - self._cached_at < self._cache_ttl_s:
            return self._cached

        results: list[CheckResult] = []
        for name, check in self._checks.items():
            started = time.perf_counter()
            try:
                await asyncio.wait_for(check(), timeout=self._timeout_s)
            except TimeoutError:
                results.append(
                    CheckResult(
                        name=name,
                        healthy=False,
                        latency_ms=round((time.perf_counter() - started) * 1000, 3),
                        detail=f"timeout>{self._timeout_s}s",
                    )
                )
            except Exception as exc:  # 依赖检查自身异常不能打挂探针
                results.append(
                    CheckResult(
                        name=name,
                        healthy=False,
                        latency_ms=round((time.perf_counter() - started) * 1000, 3),
                        detail=f"{type(exc).__name__}: {exc}",
                    )
                )
            else:
                results.append(
                    CheckResult(
                        name=name,
                        healthy=True,
                        latency_ms=round((time.perf_counter() - started) * 1000, 3),
                    )
                )

        self._cached = tuple(results)
        self._cached_at = now
        return self._cached

    def invalidate(self) -> None:
        self._cached_at = 0.0
        self._cached = ()
