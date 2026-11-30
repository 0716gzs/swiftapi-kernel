"""请求体采样的容量估算：上线前先算清楚"会写多少日志"。"""

from __future__ import annotations

from dataclasses import dataclass

SECONDS_PER_DAY = 86_400


@dataclass(frozen=True, slots=True)
class BodyLogVolume:
    qps: float
    ratio: float
    replicas: int
    sampled_per_second: float          # 集群理论值
    effective_per_second: float        # 集群实际值（受预算约束）
    effective_per_day: int
    bytes_per_day: int
    budget_per_second: float | None    # 集群预算（条/秒）
    per_replica_budget: float | None   # 每副本预算（条/秒）
    budget_limited: bool


def estimate_volume(
    *,
    qps: float,
    ratio: float,
    avg_bytes: int = 400,
    max_per_minute: int = 600,
    replicas: int = 1,
) -> BodyLogVolume:
    """按**集群口径**估算。

    - `qps` 是集群总 QPS，每副本看到 `qps / replicas`；
    - 预算 `max_per_minute` 也是集群口径，每副本分到 `max_per_minute / replicas`；
    - 单副本至少保留 1 条/分钟（与中间件一致）。
    """
    replicas = max(1, replicas)
    raw = max(0.0, qps) * max(0.0, ratio)
    per_replica_raw = raw / replicas

    if max_per_minute <= 0:
        cluster_budget_s: float | None = None
        per_replica_budget: float | None = None
        effective = raw
    else:
        per_replica_per_minute = max(1, max_per_minute // replicas)
        per_replica_budget = per_replica_per_minute / 60
        cluster_budget_s = per_replica_budget * replicas
        effective = min(per_replica_raw, per_replica_budget) * replicas

    per_day = int(effective * SECONDS_PER_DAY)
    return BodyLogVolume(
        qps=qps,
        ratio=ratio,
        replicas=replicas,
        sampled_per_second=round(raw, 2),
        effective_per_second=round(effective, 2),
        effective_per_day=per_day,
        bytes_per_day=per_day * max(avg_bytes, 0),
        budget_per_second=None if cluster_budget_s is None else round(cluster_budget_s, 2),
        per_replica_budget=None if per_replica_budget is None else round(per_replica_budget, 2),
        budget_limited=cluster_budget_s is not None and raw > cluster_budget_s,
    )


__all__ = ["SECONDS_PER_DAY", "BodyLogVolume", "estimate_volume"]
