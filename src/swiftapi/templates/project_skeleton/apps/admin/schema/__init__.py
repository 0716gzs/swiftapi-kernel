"""契约层：Create / Update / Out，继承 `StrictModel` / `OutModel`。"""

from __future__ import annotations

from __PROJECT__.apps.admin.schema.captcha import CaptchaOut
from __PROJECT__.apps.admin.schema.token import LoginRequest, Token
from __PROJECT__.apps.admin.schema.user import UserCreate, UserOut, UserUpdate

__all__ = [
    "CaptchaOut",
    "LoginRequest",
    "Token",
    "UserCreate",
    "UserOut",
    "UserUpdate",
]
