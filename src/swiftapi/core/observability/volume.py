"""请求体采样的容量估算：上线前先算清楚"会写多少日志"。"""

from __future__ import annotations

from dataclasses import dataclass

SECONDS_PER_DAY = 86_400


@dataclass(frozen=True, slots=True)
class BodyLogVolume:
    qps: float
    ratio: float
    sampled_per_second: float
    effective_per_second: float
    effective_per_day: int
    bytes_per_day: int
    budget_per_second: float | None
    budget_limited: bool


def estimate_volume(
    *,
    qps: float,
    ratio: float,
    avg_bytes: int = 400,
    max_per_minute: int = 600,
) -> BodyLogVolume:
    """`max_per_minute=0` 表示不限；否则实际吞吐受预算上限约束。"""
    raw = max(0.0, qps) * max(0.0, ratio)
    budget_per_second = (max_per_minute / 60) if max_per_minute > 0 else None
    effective = raw if budget_per_second is None else min(raw, budget_per_second)
    per_day = int(effective * SECONDS_PER_DAY)
    return BodyLogVolume(
        qps=qps,
        ratio=ratio,
        sampled_per_second=round(raw, 2),
        effective_per_second=round(effective, 2),
        effective_per_day=per_day,
        bytes_per_day=per_day * max(avg_bytes, 0),
        budget_per_second=budget_per_second,
        budget_limited=budget_per_second is not None and raw > budget_per_second,
    )


__all__ = ["SECONDS_PER_DAY", "BodyLogVolume", "estimate_volume"]
