"""登录用例：验证码 → 账号口令 → 签发 JWT。

内核的认证中间件会用同一套 `security.*` 配置校验令牌，所以这里签出来的
token 可以直接访问受保护接口（`Authorization: Bearer <token>`）。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import jwt

from swiftapi.config.settings import Settings
from swiftapi.core.db.unit_of_work import UnitOfWork
from swiftapi.core.errors.base import PermissionDenied, Unauthenticated

from __PROJECT__.apps.admin.crud.crud_user import user_crud
from __PROJECT__.apps.admin.model.user import User
from __PROJECT__.apps.admin.schema.token import LoginRequest, Token
from __PROJECT__.apps.admin.service.captcha_service import verify_captcha
from __PROJECT__.utils.security import verify_password


def _issue_token(user: User, settings: Settings) -> str:
    secret = settings.security.jwt_private_key
    if secret is None:
        raise Unauthenticated("未配置 security.jwt_private_key，无法签发令牌")
    now = datetime.now(UTC)
    claims = {
        "sub": str(user.id),
        "roles": ["admin"] if user.is_superuser else ["member"],
        "iat": now,
        "exp": now + timedelta(seconds=settings.security.access_token_ttl_s),
        "iss": settings.security.jwt_issuer,
        "aud": settings.security.jwt_audience,
    }
    return jwt.encode(
        claims,
        secret.get_secret_value(),
        algorithm=settings.security.jwt_algorithm.value,
    )


class AuthService:
    def __init__(self, uow: UnitOfWork) -> None:
        self.uow = uow

    async def login(self, payload: LoginRequest, settings: Settings) -> Token:
        # 带 captcha_id 时才校验验证码：便于本地调试，生产建议强制
        if payload.captcha_id is not None and not verify_captcha(
            payload.captcha_id, payload.captcha_code or ""
        ):
            raise PermissionDenied("验证码错误或已过期")

        async with self.uow:
            user = await user_crud.get_by_username(self.uow.session, payload.username)
            if user is None or not verify_password(payload.password, user.hashed_password):
                raise PermissionDenied("用户名或密码错误")
            if not user.is_active:
                raise PermissionDenied("账号已停用")
            token = _issue_token(user, settings)

        return Token(access_token=token, expires_in=settings.security.access_token_ttl_s)
