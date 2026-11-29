"""用户域错误：引用全局错误码，不重复定义。"""

from __future__ import annotations

from swiftapi.core.errors.base import DomainError
from swiftapi.core.errors.codes import ErrorCode


class UserEmailTaken(DomainError):
    def __init__(self, email: str) -> None:
        super().__init__(ErrorCode.USER_EMAIL_TAKEN, f"{email} 已注册")


class UserNotFound(DomainError):
    def __init__(self, user_id: object) -> None:
        super().__init__(ErrorCode.USER_NOT_FOUND, f"用户 {user_id} 不存在")


class WeakPassword(DomainError):
    def __init__(self) -> None:
        super().__init__(ErrorCode.USER_WEAK_PASSWORD, "密码强度不足")


__all__ = ["UserEmailTaken", "UserNotFound", "WeakPassword"]
