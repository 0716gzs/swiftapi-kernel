"""__ENTITY__ 数据访问：只拼查询，不做校验、不 commit。"""

from __future__ import annotations

from swiftapi.db import CRUDBase

from __PROJECT__.apps.__APP__.model.__ENTITY__ import __ENTITY_CLASS__


class CRUD__ENTITY_CLASS__(CRUDBase[__ENTITY_CLASS__]):
    """按需加查询方法，例如按名称模糊搜索。"""


__ENTITY___crud = CRUD__ENTITY_CLASS__(__ENTITY_CLASS__)
