"""Prometheus 指标：每路由 RED + 活跃请求数。

指标名遵循 OTel 语义约定，避免与社区面板不兼容。
"""

from __future__ import annotations

import time
from typing import Any

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

_requests_total = Counter(
    "http_server_requests_total",
    "HTTP 请求总数",
    ["method", "route", "status"],
)

_request_duration = Histogram(
    "http_server_request_duration_seconds",
    "HTTP 请求耗时（秒）",
    ["method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
)

_active_requests = Gauge(
    "http_server_active_requests",
    "当前正在处理的请求数",
)

_last_trace = Gauge(
    "swiftapi_info",
    "服务信息（恒为 1）",
    ["version", "env"],
)


def observe_request(*, method: str, route: str, status: int, duration_s: float) -> None:
    _requests_total.labels(method=method, route=route, status=str(status)).inc()
    _request_duration.labels(method=method, route=route).observe(duration_s)


def inc_active() -> None:
    _active_requests.inc()


def dec_active() -> None:
    _active_requests.dec()


def mark_info(*, version: str, env: str) -> None:
    _last_trace.labels(version=version, env=env).set(1)


def render_metrics() -> tuple[bytes, str]:
    return generate_latest(), CONTENT_TYPE_LATEST


# ---------------- 后台监控页用：进程内快照 ----------------

_STARTED_AT = time.time()


def snapshot(limit_routes: int = 8) -> dict[str, Any]:
    """给管理后台用的只读快照；不替代 `/metrics`，只是人看的聚合。"""
    total = 0
    by_status: dict[str, int] = {}
    by_route: dict[str, int] = {}
    for metric in _requests_total.collect():
        for sample in metric.samples:
            if not sample.name.endswith("_total"):
                continue
            count = int(sample.value)
            total += count
            status = str(sample.labels.get("status", "?"))
            by_status[status] = by_status.get(status, 0) + count
            route = f"{sample.labels.get('method', '?')} {sample.labels.get('route', '?')}"
            by_route[route] = by_route.get(route, 0) + count

    latency_count = 0
    latency_sum = 0.0
    for metric in _request_duration.collect():
        for sample in metric.samples:
            if sample.name.endswith("_count"):
                latency_count += int(sample.value)
            elif sample.name.endswith("_sum"):
                latency_sum += float(sample.value)

    errors = sum(count for status, count in by_status.items() if status.startswith("5"))
    return {
        "started_at": _STARTED_AT,
        "uptime_s": round(time.time() - _STARTED_AT, 1),
        "requests_total": total,
        "errors_total": errors,
        "by_status": dict(sorted(by_status.items())),
        "top_routes": sorted(by_route.items(), key=lambda item: item[1], reverse=True)[
            :limit_routes
        ],
        "avg_latency_ms": round(latency_sum / latency_count * 1000, 2) if latency_count else 0.0,
        "active_requests": int(_active_requests._value.get()),
    }
