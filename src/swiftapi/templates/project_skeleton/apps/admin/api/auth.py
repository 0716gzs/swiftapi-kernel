"""登录接口：验证码 + 账号口令 → JWT。

首次使用没有账号时走 `/register`（仅当表为空时开放，注册出的就是超级管理员），
之后创建用户需要 `users:write` 权限。
"""

from __future__ import annotations

from typing import Annotated

from swiftapi.config.settings import Settings
from swiftapi.core.http import Depends, Router

from __PROJECT__.apps.admin.schema.token import LoginRequest, Token
from __PROJECT__.apps.admin.schema.user import UserCreate, UserOut
from __PROJECT__.apps.admin.service.auth_service import AuthService
from __PROJECT__.apps.admin.service.user_service import UserService
from __PROJECT__.database.db import Uow

router = Router(prefix="/auth", tags=("admin",))

SettingsDep = Annotated[Settings, Depends("settings")]


@router.post("/login", summary="登录", response_model=Token, include_in_schema=False)
async def login(payload: LoginRequest, uow: Uow, settings: SettingsDep) -> Token:
    return await AuthService(uow).login(payload, settings)


@router.post("/register", summary="初始化管理员（仅首次）", status_code=201, response_model=UserOut, include_in_schema=False)
async def register_first_admin(payload: UserCreate, uow: Uow) -> UserOut:
    return UserOut.model_validate(await UserService(uow).register_first_admin(payload))
