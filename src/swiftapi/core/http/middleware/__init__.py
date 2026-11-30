"""中间件装配：顺序即安全边界，不可随意调整（架构文档 §9.2）。

Starlette 的 `add_middleware` 后加者在外层，因此这里按"内 → 外"顺序添加：
access_log → timing → body_limit → security_headers → request_id

为什么不直接用框架自带的 `max_body_size`：它在超限时返回 text/plain 的 413，
破坏"所有错误都是 problem+json"的契约，故保留自研实现（见 body_limit.py）。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from swiftapi.config.environments import is_production
from swiftapi.config.settings import Settings
from swiftapi.core.admin.session import AdminSessionCodec
from swiftapi.core.http.cors import CORSMiddleware
from swiftapi.core.http.middleware.access_log import AccessLogMiddleware
from swiftapi.core.http.middleware.auth import AuthMiddleware
from swiftapi.core.http.middleware.body_limit import BodyLimitMiddleware
from swiftapi.core.http.middleware.rate_limit import RateLimitMiddleware
from swiftapi.core.http.middleware.request_body import RequestBodyLogMiddleware
from swiftapi.core.http.middleware.request_id import RequestIDMiddleware
from swiftapi.core.http.middleware.security_headers import SecurityHeadersMiddleware
from swiftapi.core.http.middleware.tenant import TenantMiddleware
from swiftapi.core.http.middleware.timing import TimingMiddleware

if TYPE_CHECKING:  # pragma: no cover
    from swiftapi.core.http.app import App

__all__ = [
    "AccessLogMiddleware",
    "AuthMiddleware",
    "BodyLimitMiddleware",
    "CORSMiddleware",
    "RateLimitMiddleware",
    "RequestBodyLogMiddleware",
    "RequestIDMiddleware",
    "SecurityHeadersMiddleware",
    "TenantMiddleware",
    "TimingMiddleware",
    "install_default_middlewares",
]


def install_default_middlewares(
    app: App,
    settings: Settings,
    *,
    tenant_resolver: object | None = None,
    auth_verifier: object | None = None,
    rate_limit_cache: object | None = None,
) -> None:
    if settings.observability.log_request_body:
        app.add_middleware(RequestBodyLogMiddleware, settings=settings)
    app.add_middleware(AccessLogMiddleware, enabled=settings.server.access_log)
    app.add_middleware(TimingMiddleware)
    app.add_middleware(BodyLimitMiddleware, max_bytes=settings.server.max_request_body_bytes)
    app.add_middleware(SecurityHeadersMiddleware, hsts=is_production(settings))
    if settings.security.cors_allow_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.security.cors_allow_origins,
            allow_credentials=True,
        )
    if rate_limit_cache is not None:
        app.add_middleware(
            RateLimitMiddleware, settings=settings, cache=rate_limit_cache
        )
    if tenant_resolver is not None:
        app.add_middleware(
            TenantMiddleware, settings=settings, resolver=tenant_resolver
        )
    if auth_verifier is not None or settings.admin.enabled:
        codec = AdminSessionCodec(settings) if settings.admin.enabled else None
        app.add_middleware(
            AuthMiddleware,
            verifier=auth_verifier,
            admin_codec=codec,
            admin_path=settings.admin.path,
        )
    app.add_middleware(RequestIDMiddleware)
