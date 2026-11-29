"""ORM → DTO 显式映射：白名单字段，避免内部列（password_hash）泄漏。"""

from __future__ import annotations

from swiftapi.modules.users.model.user import User
from swiftapi.modules.users.schema.user import UserOut


def to_user_out(user: User) -> UserOut:
    return UserOut(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        status=user.status,
        created_at=user.created_at,
    )


__all__ = ["to_user_out"]
