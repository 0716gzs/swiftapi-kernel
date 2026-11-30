"""采样容量估算：会不会撞预算、每天写多少。"""

from __future__ import annotations

from swiftapi.core.observability.volume import estimate_volume


def test_basic_volume() -> None:
    volume = estimate_volume(qps=1000, ratio=0.05, avg_bytes=400, max_per_minute=600)
    assert volume.sampled_per_second == 50.0
    assert volume.budget_per_second == 10.0
    assert volume.budget_limited is True
    assert volume.effective_per_second == 10.0
    assert volume.effective_per_day == 10 * 86_400
    assert volume.bytes_per_day == 10 * 86_400 * 400


def test_unlimited_budget() -> None:
    volume = estimate_volume(qps=100, ratio=1.0, max_per_minute=0)
    assert volume.budget_per_second is None
    assert volume.budget_limited is False
    assert volume.effective_per_second == 100.0


def test_low_qps_not_limited() -> None:
    volume = estimate_volume(qps=100, ratio=0.05, max_per_minute=600)
    assert volume.sampled_per_second == 5.0
    assert volume.budget_limited is False
    assert volume.effective_per_second == 5.0


def test_budget_is_split_across_replicas() -> None:
    """集群预算 600/分钟、3 副本 → 每副本 200/分钟（3.33/s），总量不超过集群预算。"""
    volume = estimate_volume(qps=3000, ratio=0.5, max_per_minute=600, replicas=3)
    assert volume.replicas == 3
    assert volume.sampled_per_second == 1500.0
    assert volume.per_replica_budget == 3.33
    assert volume.budget_per_second == 10.0
    assert volume.budget_limited is True
    # 每副本 3.33/s × 3 ≈ 10/s，而不是 1500/s
    assert volume.effective_per_second == 10.0


def test_replicas_larger_than_budget_keeps_one_per_minute() -> None:
    """副本数 > 预算时，每个副本仍保留 1 条/分钟（不退化成关闭）。"""
    volume = estimate_volume(qps=100, ratio=1.0, max_per_minute=3, replicas=5)
    assert volume.per_replica_budget == round(1 / 60, 2)
    assert volume.effective_per_second == round(5 / 60, 2)
