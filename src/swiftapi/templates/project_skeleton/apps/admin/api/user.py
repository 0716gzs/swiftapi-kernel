"""用户接口：只做 HTTP 适配与参数绑定，业务在 service。"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from swiftapi.core.http import Depends, Query, Router
from swiftapi.core.security.principal import Principal, require_permission

from __PROJECT__.apps.admin.schema.user import UserCreate, UserOut, UserUpdate
from __PROJECT__.apps.admin.service.user_service import UserService
from __PROJECT__.common.pagination import Page, to_page
from __PROJECT__.database.db import Uow

router = Router(prefix="/users", tags=("admin",))

Write = Annotated[Principal, Depends(require_permission("users:write"))]
Read = Annotated[Principal, Depends(require_permission("users:read"))]


@router.post("", summary="创建用户", status_code=201, response_model=UserOut, include_in_schema=False)
async def create_user(payload: UserCreate, uow: Uow, _: Write) -> UserOut:
    return UserOut.model_validate(await UserService(uow).create(payload))


@router.get("", summary="用户列表", response_model=Page[UserOut], include_in_schema=False)
async def list_users(
    uow: Uow,
    _: Read,
    keyword: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(20)] = 20,
    offset: Annotated[int, Query(0)] = 0,
) -> dict[str, object]:
    rows, total = await UserService(uow).list(limit=limit, offset=offset, keyword=keyword)
    return to_page(rows, total, limit=limit, offset=offset, schema=UserOut)


@router.get("/{user_id}", summary="用户详情", response_model=UserOut, include_in_schema=False)
async def get_user(user_id: UUID, uow: Uow, _: Read) -> UserOut:
    return UserOut.model_validate(await UserService(uow).get(user_id))


@router.patch("/{user_id}", summary="更新用户", response_model=UserOut, include_in_schema=False)
async def update_user(user_id: UUID, payload: UserUpdate, uow: Uow, _: Write) -> UserOut:
    return UserOut.model_validate(await UserService(uow).update(user_id, payload))


@router.delete("/{user_id}", summary="删除用户", status_code=204, include_in_schema=False)
async def delete_user(user_id: UUID, uow: Uow, _: Write) -> None:
    await UserService(uow).delete(user_id)
