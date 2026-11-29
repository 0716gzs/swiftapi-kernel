"""`BaseModel`：通用 ORM 基类（**用户可直接导入使用**）。

与 `TenantScopedModel` 的分工见架构文档 §17.5：
- 本类不感知租户，任何表都可以继承；
- 租户表继承 `TenantScopedModel`（它再加 tenant_id 与自动过滤）。

约束：
- 禁止直接继承 `sqlalchemy.orm.DeclarativeBase`（ruff banned-api 已拦截）；
- 禁止在模型文件里手写 `Table(...)` 或调用 `create_all()`。
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, ClassVar

from sqlalchemy import JSON, DateTime, MetaData, Numeric, Uuid
from sqlalchemy.orm import DeclarativeBase

from swiftapi.core.db.snapshot import ColumnSnapshot, TableSnapshot

NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(table_name)s_%(column_0_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class BaseModel(DeclarativeBase):
    """所有业务表的根基类。抽象类，不映射任何表。"""

    __abstract__ = True

    metadata = MetaData(naming_convention=NAMING_CONVENTION)

    # 统一类型推导：`Mapped[dict]` 自动落 JSON，`Mapped[datetime]` 自动带时区
    type_annotation_map: ClassVar[dict[Any, Any]] = {
        dict[str, Any]: JSON,
        list[str]: JSON,
        datetime: DateTime(timezone=True),
        Decimal: Numeric(18, 6),
        "UUID": Uuid(as_uuid=True),
    }

    # 命名空间：PG 上是 schema，MySQL/SQLite 上由适配器映射为表前缀（§16.6）
    __module_schema__: ClassVar[str] = "public"
    __tenant_scoped__: ClassVar[bool] = False
    __allow_tenant_column__: ClassVar[bool] = False

    def __init_subclass__(cls, **kwargs: Any) -> None:
        # 必须在 super() 之前检查：SQLAlchemy 的声明式映射会把继承来的列写进 cls.__dict__
        declared = set(cls.__dict__)
        is_abstract = bool(cls.__dict__.get("__abstract__", False))
        tenant_scoped = bool(cls.__tenant_scoped__)
        allow_tenant_column = bool(cls.__allow_tenant_column__)
        if not is_abstract and "tenant_id" in declared:
            if tenant_scoped:
                raise TypeError(
                    f"{cls.__name__} 继承自 TenantScopedModel，tenant_id 由基类提供，"
                    "请删除重复声明"
                )
            if not allow_tenant_column:
                raise TypeError(
                    f"{cls.__name__} 是非租户模型，禁止声明 tenant_id；"
                    "如需记录租户维度但允许跨租户查询，"
                    "请显式设置 __allow_tenant_column__ = True"
                )
        super().__init_subclass__(**kwargs)
        # 命名空间写进 Table.info：迁移引擎按它决定 schema / 表前缀（§16.6）
        table = cls.__dict__.get("__table__")
        if table is not None:
            table.info["module_schema"] = str(cls.__module_schema__)

    @classmethod
    def namespace(cls) -> str:
        return cls.__module_schema__

    @classmethod
    def table_name(cls) -> str:
        name = cls.__dict__.get("__tablename__")
        if not isinstance(name, str):
            raise TypeError(f"{cls.__name__} 未声明 __tablename__")
        return name

    @classmethod
    def qualified_name(cls) -> str:
        """逻辑限定名：`users.user`。物理落点由方言适配器决定。"""
        return f"{cls.namespace()}.{cls.table_name()}"

    @classmethod
    def __snapshot__(cls) -> TableSnapshot:
        """结构快照：迁移引擎与 `db check` 的唯一输入。"""
        table = getattr(cls, "__table__", None)
        if table is None:
            raise TypeError(f"{cls.__name__} 不是映射类，无法生成快照")

        columns = tuple(
            ColumnSnapshot(
                name=column.name,
                type=str(column.type),
                nullable=bool(column.nullable),
                primary_key=bool(column.primary_key),
                has_default=column.default is not None or column.server_default is not None,
            )
            for column in table.columns
        )
        indexes = tuple(sorted(index.name for index in table.indexes if index.name))
        uniques = tuple(
            sorted(constraint.name for constraint in table.constraints if constraint.name)
        )
        return TableSnapshot(
            namespace=cls.namespace(),
            name=cls.table_name(),
            qualified_name=cls.qualified_name(),
            tenant_scoped=cls.__tenant_scoped__,
            columns=columns,
            indexes=indexes,
            unique_constraints=uniques,
        )
