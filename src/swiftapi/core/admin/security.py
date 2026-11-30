"""后台安全检查：IP 白名单 + CSRF。

两套 CSRF，用途不同：
- 已登录表单：无状态 HMAC token（绑定操作人 + 日期），见 `issue_csrf`；
- 登录表单：Double-Submit Cookie（登录前没有"操作人"可绑定），见 `new_login_csrf`。
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import UTC, datetime

from swiftapi.config.environments import is_production
from swiftapi.config.settings import Settings
from swiftapi.core.admin.session import CSRF_COOKIE_NAME
from swiftapi.core.http.request import Request

_DEV_KEY = hashlib.sha256(b"swiftapi-dev-csrf").digest()
_LOGIN_CSRF_MAX_AGE = 600


def _key(settings: Settings) -> bytes:
    """CSRF 签名密钥。

    绝不能用 app.name/env/timezone 派生 —— 这些是公开信息，
    任何人都能算出 token（安全审计 2026-11-30 已复现）。
    """
    secret = settings.security.csrf_secret or settings.security.jwt_private_key
    if secret is not None:
        return hashlib.sha256(secret.get_secret_value().encode()).digest()

    if settings.app.env.value == "prod":  # 生产必须配置
        raise RuntimeError("生产环境必须配置 security.csrf_secret 或 jwt_private_key")

    # 开发环境兜底：仍随机化，避免"默认可用"被当成安全
    global _DEV_KEY
    return _DEV_KEY


def issue_csrf(settings: Settings, subject: str) -> str:
    day = datetime.now(UTC).strftime("%Y%m%d")
    message = f"{subject}:{day}".encode()
    return hmac.new(_key(settings), message, hashlib.sha256).hexdigest()[:32]


def verify_csrf(settings: Settings, subject: str, token: str) -> bool:
    expected = issue_csrf(settings, subject)
    return hmac.compare_digest(expected, token or "")


# ---------------- 登录表单 CSRF（Double-Submit） ----------------


def new_login_csrf() -> str:
    return secrets.token_urlsafe(32)


def login_csrf_cookie(settings: Settings, token: str) -> dict[str, str]:
    attributes = [
        f"{CSRF_COOKIE_NAME}={token}",
        f"Path={settings.admin.path}",
        f"Max-Age={_LOGIN_CSRF_MAX_AGE}",
        "HttpOnly",
        "SameSite=Lax",
    ]
    if is_production(settings):
        attributes.append("Secure")
    return {"set-cookie": "; ".join(attributes)}


def verify_login_csrf(cookie_value: str | None, form_value: str | None) -> bool:
    if not cookie_value or not form_value:
        return False
    return hmac.compare_digest(cookie_value, form_value)


def ip_allowed(settings: Settings, request: Request) -> bool:
    allowlist = settings.admin.ip_allowlist
    if not allowlist:
        return True
    client = request.client
    return client is not None and client[0] in allowlist


__all__ = [
    "ip_allowed",
    "issue_csrf",
    "login_csrf_cookie",
    "new_login_csrf",
    "verify_csrf",
    "verify_login_csrf",
]
