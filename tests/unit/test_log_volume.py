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
