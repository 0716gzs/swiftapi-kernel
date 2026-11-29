"""后台安全检查：IP 白名单 + CSRF（无状态 HMAC token）。"""

from __future__ import annotations

import hashlib
import hmac
from datetime import UTC, datetime

from swiftapi.config.settings import Settings
from swiftapi.core.http.request import Request


def _key(settings: Settings) -> bytes:
    # 无独立密钥时退化为 app+env 派生；生产应配置独立 secret（见 §22.9）
    material = f"{settings.app.name}:{settings.app.env.value}:{settings.app.timezone}"
    return hashlib.sha256(material.encode()).digest()


def issue_csrf(settings: Settings, subject: str) -> str:
    day = datetime.now(UTC).strftime("%Y%m%d")
    message = f"{subject}:{day}".encode()
    return hmac.new(_key(settings), message, hashlib.sha256).hexdigest()[:32]


def verify_csrf(settings: Settings, subject: str, token: str) -> bool:
    expected = issue_csrf(settings, subject)
    return hmac.compare_digest(expected, token)


def ip_allowed(settings: Settings, request: Request) -> bool:
    allowlist = settings.admin.ip_allowlist
    if not allowlist:
        return True
    client = request.client
    return client is not None and client[0] in allowlist


__all__ = ["ip_allowed", "issue_csrf", "verify_csrf"]
