"""后台会话：HMAC 签名的 HttpOnly Cookie（无服务端 session 表）。

为什么不是"内存 session 字典"：多进程/热重载会丢会话，运维体验很差；
为什么不是 JWT 库：这里只需要"签名 + 过期"，自签格式更小、无算法混淆风险。

吊销策略：Cookie 只活 `admin.session_ttl_s`；账号被禁用/改密后，
每次后台请求都会回库校验账号状态（见 views.require_identity），所以禁用立即生效。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from swiftapi.config.environments import is_production
from swiftapi.config.settings import Settings
from swiftapi.core.admin.accounts import AdminUser

COOKIE_NAME = "swiftapi_admin"
CSRF_COOKIE_NAME = "swiftapi_admin_csrf"
_SESSION_VERSION = "v1"
_DOMAIN = b"swiftapi-admin-session:"
_EPHEMERAL_KEY = secrets.token_bytes(32)  # 开发环境没配密钥时的进程级随机密钥


def _base64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _unbase64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _signing_key(settings: Settings) -> bytes:
    security = settings.security
    secret = security.csrf_secret or security.jwt_private_key
    if secret is None:
        if is_production(settings):
            raise RuntimeError("生产环境必须配置 security.csrf_secret 或 jwt_private_key")
        # 开发环境用进程级随机密钥：重启即失效，但至少不可预测
        return _EPHEMERAL_KEY
    return hashlib.sha256(_DOMAIN + secret.get_secret_value().encode()).digest()


@dataclass(frozen=True, slots=True)
class SessionClaims:
    user_id: UUID
    role: str
    tenant_slug: str | None
    issued_at: int
    expires_at: int
    epoch: int = 0


class AdminSessionCodec:
    """签发/校验会话 Cookie。"""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._key = _signing_key(settings)

    # ---------------- token ----------------

    def issue(self, user: AdminUser, *, now: float | None = None) -> str:
        issued = int(now if now is not None else time.time())
        expires = issued + int(self.settings.admin.session_ttl_s)
        # 未绑定租户的后台账号落到默认租户：否则多租户开启时后台请求会缺租户
        tenant_slug = user.tenant_slug or (
            self.settings.tenant.default_slug if self.settings.tenant.enabled else None
        )
        payload = {
            "sub": str(user.id),
            "role": user.role,
            "ten": tenant_slug,
            "iat": issued,
            "exp": expires,
            "ep": int(user.session_epoch or 0),
            "n": secrets.token_hex(8),
        }
        body = _base64(
            json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        )
        signature = _base64(hmac.new(self._key, body.encode("ascii"), hashlib.sha256).digest())
        return f"{_SESSION_VERSION}.{body}.{signature}"

    def verify(self, token: str, *, now: float | None = None) -> SessionClaims | None:
        try:
            version, body, signature = token.split(".")
            if version != _SESSION_VERSION:
                return None
            expected = _base64(hmac.new(self._key, body.encode("ascii"), hashlib.sha256).digest())
            if not hmac.compare_digest(signature, expected):
                return None
            payload = json.loads(_unbase64(body))
            expires = int(payload["exp"])
            if expires <= int(now if now is not None else time.time()):
                return None
            return SessionClaims(
                user_id=UUID(str(payload["sub"])),
                role=str(payload.get("role") or "admin_viewer"),
                tenant_slug=payload.get("ten"),
                issued_at=int(payload.get("iat") or 0),
                expires_at=expires,
                epoch=int(payload.get("ep") or 0),
            )
        except (ValueError, TypeError, KeyError):
            return None

    # ---------------- Cookie ----------------

    def cookie_headers(self, token: str) -> dict[str, str]:
        max_age = int(self.settings.admin.session_ttl_s)
        attributes = [
            f"{COOKIE_NAME}={token}",
            f"Path={self.settings.admin.path}",
            f"Max-Age={max_age}",
            "HttpOnly",
            "SameSite=Lax",
        ]
        if is_production(self.settings):
            attributes.append("Secure")
        return {"set-cookie": "; ".join(attributes)}

    def clear_headers(self) -> dict[str, str]:
        attributes = [
            f"{COOKIE_NAME}=",
            f"Path={self.settings.admin.path}",
            "Max-Age=0",
            "HttpOnly",
            "SameSite=Lax",
        ]
        if is_production(self.settings):
            attributes.append("Secure")
        return {"set-cookie": "; ".join(attributes)}


def now_utc() -> datetime:
    return datetime.now(UTC)


__all__ = [
    "COOKIE_NAME",
    "CSRF_COOKIE_NAME",
    "AdminSessionCodec",
    "SessionClaims",
    "now_utc",
]
