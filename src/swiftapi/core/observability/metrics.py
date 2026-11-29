"""Prometheus 指标：每路由 RED + 活跃请求数。

指标名遵循 OTel 语义约定，避免与社区面板不兼容。
"""

from __future__ import annotations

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
