"""__ENTITY__ 接口：标准 CRUD，业务在 service。

生产环境建议给写接口加上权限依赖：

    from swiftapi.core.security.principal import Principal, require_permission
    Write = Annotated[Principal, Depends(require_permission("__APP__:write"))]
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from swiftapi.core.http import Query, Router

from __PROJECT__.apps.__APP__.schema.__ENTITY__ import (
    __ENTITY_CLASS__Create,
    __ENTITY_CLASS__Out,
    __ENTITY_CLASS__Update,
)
from __PROJECT__.apps.__APP__.service.__ENTITY___service import __ENTITY_CLASS__Service
from __PROJECT__.common.pagination import Page, to_page
from __PROJECT__.database.db import Uow

router = Router(tags=("__APP__",))


@router.post("", summary="创建 __ENTITY__", status_code=201, response_model=__ENTITY_CLASS__Out)
async def create___ENTITY__(payload: __ENTITY_CLASS__Create, uow: Uow) -> __ENTITY_CLASS__Out:
    return __ENTITY_CLASS__Out.model_validate(await __ENTITY_CLASS__Service(uow).create(payload))


@router.get("", summary="__ENTITY__ 列表", response_model=Page[__ENTITY_CLASS__Out])
async def list___ENTITY__(
    uow: Uow,
    limit: Annotated[int, Query(20)] = 20,
    offset: Annotated[int, Query(0)] = 0,
) -> dict[str, object]:
    rows, total = await __ENTITY_CLASS__Service(uow).list(limit=limit, offset=offset)
    return to_page(rows, total, limit=limit, offset=offset, schema=__ENTITY_CLASS__Out)


@router.get("/{row_id}", summary="__ENTITY__ 详情", response_model=__ENTITY_CLASS__Out)
async def get___ENTITY__(row_id: UUID, uow: Uow) -> __ENTITY_CLASS__Out:
    return __ENTITY_CLASS__Out.model_validate(await __ENTITY_CLASS__Service(uow).get(row_id))


@router.patch("/{row_id}", summary="更新 __ENTITY__", response_model=__ENTITY_CLASS__Out)
async def update___ENTITY__(
    row_id: UUID, payload: __ENTITY_CLASS__Update, uow: Uow
) -> __ENTITY_CLASS__Out:
    row = await __ENTITY_CLASS__Service(uow).update(row_id, payload)
    return __ENTITY_CLASS__Out.model_validate(row)


@router.delete("/{row_id}", summary="删除 __ENTITY__", status_code=204)
async def delete___ENTITY__(row_id: UUID, uow: Uow) -> None:
    await __ENTITY_CLASS__Service(uow).delete(row_id)
