"""已认证主体与权限判定（架构文档 §10.9）。

认证方式（JWT/OIDC）在 P4 接入；这里定义"认证之后长什么样"以及"怎么判权"。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from uuid import UUID

from swiftapi.core.errors.base import PermissionDenied, Unauthenticated
from swiftapi.core.http.request import Request

ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "admin": frozenset(
        {
            "users:read",
            "users:write",
            "admin:view",
            "admin:create",
            "admin:edit",
            "admin:export",
            "admin:manage",
            "admin:dangerous",
        }
    ),
    "member": frozenset({"users:read"}),
}


def register_role(role: str, permissions: frozenset[str]) -> None:
    """应用可以扩展自己的角色（内核只内置 admin/member 两种）。"""
    ROLE_PERMISSIONS[role] = permissions


@dataclass(frozen=True, slots=True)
class Principal:
    subject: UUID
    roles: frozenset[str] = field(default_factory=frozenset)
    tenant_id: UUID | None = None
    tenants: frozenset[str] = field(default_factory=frozenset)

    @property
    def permissions(self) -> frozenset[str]:
        granted: set[str] = set()
        for role in self.roles:
            granted |= ROLE_PERMISSIONS.get(role, frozenset())
        return frozenset(granted)

    def can(self, permission: str) -> bool:
        return permission in self.permissions


def current_principal(request: Request) -> Principal:
    principal = request.state.get("principal")
    if not isinstance(principal, Principal):
        raise Unauthenticated("缺少认证信息")
    return principal


def require_permission(permission: str) -> Callable[[Request], Principal]:
    def dependency(request: Request) -> Principal:
        principal = current_principal(request)
        if not principal.can(permission):
            raise PermissionDenied(f"缺少权限: {permission}")
        return principal

    return dependency


__all__ = [
    "ROLE_PERMISSIONS",
    "Principal",
    "current_principal",
    "register_role",
    "require_permission",
]
