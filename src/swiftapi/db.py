"""公共模型 API：业务代码只从这里导入基类与 Mixin。

    from swiftapi.db import BaseModel, TenantScopedModel, SoftDeleteMixin

为什么需要这层门面：`core/db` 是内核实现，业务模块不应依赖其内部路径；
同时把"两个 BaseModel"的分工固定在唯一入口上（架构文档 §17.5.7）。
"""

from __future__ import annotations

from swiftapi.core.db.base_model import NAMING_CONVENTION, BaseModel
from swiftapi.core.db.crud import CRUDBase
from swiftapi.core.db.mixins import AuditMixin, SoftDeleteMixin, TimestampMixin, VersionMixin
from swiftapi.core.db.snapshot import ColumnSnapshot, TableSnapshot
from swiftapi.core.db.tenant_model import TenantScopedModel
from swiftapi.core.db.types import (
    JSONType,
    LongText,
    Money,
    ShortText,
    TZDateTime,
    UUIDType,
)
from swiftapi.core.db.unit_of_work import UnitOfWork

# 短别名：偏好简洁写法的团队可用 `Model` / `TenantModel`
Model = BaseModel
TenantModel = TenantScopedModel

__all__ = [
    "NAMING_CONVENTION",
    "AuditMixin",
    "BaseModel",
    "CRUDBase",
    "ColumnSnapshot",
    "JSONType",
    "LongText",
    "Model",
    "Money",
    "ShortText",
    "SoftDeleteMixin",
    "TZDateTime",
    "TableSnapshot",
    "TenantModel",
    "TenantScopedModel",
    "TimestampMixin",
    "UUIDType",
    "UnitOfWork",
    "VersionMixin",
]
