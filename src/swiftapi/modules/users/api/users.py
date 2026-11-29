"""用户接口：只做 HTTP 适配，零业务逻辑。"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from swiftapi.core.http import Depends, Query, Request, Response, Router
from swiftapi.core.security.principal import Principal, require_permission
from swiftapi.db import UnitOfWork
from swiftapi.modules.users.mappers import to_user_out
from swiftapi.modules.users.schema.user import UserCreate, UserOut, UserUpdate
from swiftapi.modules.users.service.user import UserService

router = Router(tags=("users",))

TenantId = Annotated[UUID, "当前租户"]


def _tenant_id(request: Request) -> UUID:
    from uuid import UUID as _UUID

    from swiftapi.config.constants import DEFAULT_TENANT_ID
    from swiftapi.core.tenant.context import current_tenant

    context = current_tenant()
    if context is not None:
        return context.id
    fallback = request.state.get("tenant_id")
    return _UUID(str(fallback)) if fallback else DEFAULT_TENANT_ID


@router.get("", summary="用户列表", response_model=None)
async def list_users(
    request: Request,
    uow: Annotated[UnitOfWork, Depends("uow")],
    principal: Annotated[Principal, Depends(require_permission("users:read"))],
    limit: Annotated[int, Query(20)] = 20,
    offset: Annotated[int, Query(0)] = 0,
    status: Annotated[str | None, Query(None)] = None,
) -> dict[str, object]:
    rows, total = await UserService(uow).list(
        tenant_id=_tenant_id(request),
        principal=principal,
        limit=limit,
        offset=offset,
        status=status,
    )
    return {
        "items": [to_user_out(row).model_dump(mode="json") for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.post("", summary="创建用户", status_code=201, response_model=UserOut)
async def create_user(
    request: Request,
    payload: UserCreate,
    uow: Annotated[UnitOfWork, Depends("uow")],
    principal: Annotated[Principal, Depends(require_permission("users:write"))],
) -> UserOut:
    user = await UserService(uow).create(
        payload, tenant_id=_tenant_id(request), principal=principal
    )
    return to_user_out(user)


@router.get("/{user_id}", summary="用户详情", response_model=UserOut)
async def get_user(
    request: Request,
    user_id: UUID,
    uow: Annotated[UnitOfWork, Depends("uow")],
    principal: Annotated[Principal, Depends(require_permission("users:read"))],
) -> UserOut:
    user = await UserService(uow).get(
        user_id, tenant_id=_tenant_id(request), principal=principal
    )
    return to_user_out(user)


@router.patch("/{user_id}", summary="更新用户", response_model=UserOut)
async def update_user(
    request: Request,
    user_id: UUID,
    payload: UserUpdate,
    uow: Annotated[UnitOfWork, Depends("uow")],
    principal: Annotated[Principal, Depends(require_permission("users:write"))],
) -> UserOut:
    user = await UserService(uow).update(
        user_id, payload, tenant_id=_tenant_id(request), principal=principal
    )
    return to_user_out(user)


@router.delete("/{user_id}", summary="删除用户", status_code=204)
async def delete_user(
    request: Request,
    user_id: UUID,
    uow: Annotated[UnitOfWork, Depends("uow")],
    principal: Annotated[Principal, Depends(require_permission("users:write"))],
) -> Response:
    await UserService(uow).delete(
        user_id, tenant_id=_tenant_id(request), principal=principal
    )
    return Response(b"", status_code=204)


__all__ = ["router"]
