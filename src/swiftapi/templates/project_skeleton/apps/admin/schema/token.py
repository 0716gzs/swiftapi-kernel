"""登录与令牌契约。"""

from __future__ import annotations

from pydantic import Field

from swiftapi.core.validation.base import StrictModel


class LoginRequest(StrictModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=8, max_length=128)
    captcha_id: str | None = Field(default=None, max_length=64)
    captcha_code: str | None = Field(default=None, max_length=16)


class Token(StrictModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
