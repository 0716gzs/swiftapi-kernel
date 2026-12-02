"""数据访问层：`CRUDBase` 子类，只拼查询，不含业务规则。"""

from __future__ import annotations

from __PROJECT__.apps.admin.crud.crud_user import CRUDUser, user_crud

__all__ = ["CRUDUser", "user_crud"]
