"""`TenantScopedModel`：租户隔离基类（架构文档 §17.5）。

= `BaseModel` + `tenant_id` + 查询自动过滤 + 约束改写。

使用方式：
    from swiftapi.db import TenantScopedModel

    class Invoice(TenantScopedModel):
        __tablename__ = "invoice"

**不要手写 tenant_id** —— 基类已提供，重复声明会直接报错。
"""

from __future__ import annotations

from typing import ClassVar
from uuid import UUID

from sqlalchemy.orm import Mapped, mapped_column

from swiftapi.config.constants import DEFAULT_TENANT_ID
from swiftapi.core.db.base_model import BaseModel
from swiftapi.core.db.types import UUIDType


class TenantScopedModel(BaseModel):
    """所有"属于某个租户"的业务表的基类。"""

    __abstract__ = True
    __tenant_scoped__: ClassVar[bool] = True

    tenant_id: Mapped[UUID] = mapped_column(
        UUIDType,
        nullable=False,
        default=DEFAULT_TENANT_ID,
        index=True,
        doc="租户标识；由 before_insert 事件按当前上下文填充，业务代码不得显式赋值",
    )

    @classmethod
    def qualified_name(cls) -> str:
        """租户表的逻辑名额外带租户维度，便于迁移引擎按策略 fan-out。"""
        return f"{cls.namespace()}.{cls.table_name()}"
