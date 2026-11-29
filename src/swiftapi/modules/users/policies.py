"""授权策略：抛领域错误，不抛 HTTP 异常（service 不依赖 HTTP）。"""

from __future__ import annotations

from swiftapi.core.errors.base import PermissionDenied
from swiftapi.core.security.principal import Principal


def require_read(principal: Principal) -> None:
    if not principal.can("users:read"):
        raise PermissionDenied("缺少权限: users:read")


def require_write(principal: Principal) -> None:
    if not principal.can("users:write"):
        raise PermissionDenied("缺少权限: users:write")


__all__ = ["require_read", "require_write"]
