"""结构快照：模型的"可比较表示"。

迁移引擎只认这个快照——模型是唯一真相，DDL 由快照 diff 得出。
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Any, cast

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Integer,
    MetaData,
    Numeric,
    String,
    Text,
    Uuid,
)
from sqlalchemy.engine import Connection
from sqlalchemy.engine.interfaces import Dialect
from sqlalchemy.inspection import inspect

from swiftapi.core.db.dialects.base import DialectAdapter


@dataclass(frozen=True, slots=True)
class ColumnSpec:
    name: str
    type_sql: str  # 生成迁移时那个方言的 SQL（人类阅读 / 旧文件回退用）
    nullable: bool
    primary_key: bool = False
    default: str | None = None
    # 方言无关的类型标识：执行时按目标方言重新编译，保证同一份迁移能跨方言
    type_key: str | None = None


@dataclass(frozen=True, slots=True)
class IndexSpec:
    name: str
    columns: tuple[str, ...]
    unique: bool = False
    where: str | None = None


@dataclass(frozen=True, slots=True)
class TableSpec:
    namespace: str
    name: str
    columns: tuple[ColumnSpec, ...] = field(default_factory=tuple)
    indexes: tuple[IndexSpec, ...] = field(default_factory=tuple)

    @property
    def key(self) -> str:
        return f"{self.namespace}.{self.name}"

    @property
    def primary_key(self) -> tuple[str, ...]:
        return tuple(column.name for column in self.columns if column.primary_key)


@dataclass(frozen=True, slots=True)
class SchemaSnapshot:
    """键为逻辑名 `namespace.table`，与方言无关。"""

    tables: dict[str, TableSpec] = field(default_factory=dict)

    def to_json(self) -> str:
        return json.dumps(
            {key: asdict(table) for key, table in sorted(self.tables.items())},
            ensure_ascii=False,
            sort_keys=True,
        )

    @classmethod
    def from_json(cls, payload: str | dict[str, Any]) -> SchemaSnapshot:
        data = json.loads(payload) if isinstance(payload, str) else payload
        tables: dict[str, TableSpec] = {}
        for key, raw in data.items():
            tables[key] = TableSpec(
                namespace=raw["namespace"],
                name=raw["name"],
                columns=tuple(ColumnSpec(**column) for column in raw.get("columns", [])),
                indexes=tuple(
                    IndexSpec(
                        name=index["name"],
                        columns=tuple(index["columns"]),
                        unique=index.get("unique", False),
                        where=index.get("where"),
                    )
                    for index in raw.get("indexes", [])
                ),
            )
        return cls(tables=tables)


def type_key(type_: Any) -> str:
    """抽象类型 → 方言无关标识（迁移文件里只存这个）。"""
    impl = getattr(type_, "impl", type_)
    if isinstance(type_, Uuid) or isinstance(impl, Uuid):
        return "uuid"
    if isinstance(type_, DateTime) or isinstance(impl, DateTime):
        timezone = bool(getattr(type_, "timezone", False) or getattr(impl, "timezone", False))
        return "timestamp_tz" if timezone else "timestamp"
    if isinstance(type_, Text) or isinstance(impl, Text):
        return "text"
    if isinstance(type_, JSON) or isinstance(impl, JSON):
        return "json"
    if isinstance(type_, Boolean) or isinstance(impl, Boolean):
        return "boolean"
    if isinstance(type_, BigInteger) or isinstance(impl, BigInteger):
        return "bigint"
    if isinstance(type_, Integer) or isinstance(impl, Integer):
        return "integer"
    if isinstance(type_, Numeric) or isinstance(impl, Numeric):
        numeric = type_ if isinstance(type_, Numeric) else impl
        return f"numeric({numeric.precision},{numeric.scale})"
    if isinstance(type_, String) or isinstance(impl, String):
        string = type_ if isinstance(type_, String) else impl
        return f"varchar({string.length})" if string.length else "text"
    return f"raw:{type_}"


_SIMPLE_TYPES: dict[str, Any] = {
    "uuid": lambda: Uuid(as_uuid=True),
    "timestamp_tz": lambda: DateTime(timezone=True),
    "timestamp": lambda: DateTime(),
    "text": lambda: Text(),
    "json": lambda: JSON(),
    "boolean": lambda: Boolean(),
    "bigint": lambda: BigInteger(),
    "integer": lambda: Integer(),
}


def _type_from_key(key: str) -> Any | None:
    if key.startswith("varchar("):
        return String(int(key[8:-1]))
    if key.startswith("numeric("):
        precision, _, scale = key[8:-1].partition(",")
        return Numeric(int(precision), int(scale))
    factory = _SIMPLE_TYPES.get(key)
    return factory() if factory is not None else None


def type_sql_for(column: ColumnSpec, dialect: Dialect) -> str:
    """按目标方言编译列类型；旧迁移没有 type_key 时回退到保存的 SQL。"""
    key = column.type_key
    if not key:
        return column.type_sql
    if key.startswith("raw:"):
        return key[4:]
    if key == "timestamp_tz" and dialect.name == "mysql":
        from sqlalchemy.dialects.mysql import DATETIME

        return str(DATETIME(fsp=6).compile(dialect=dialect))
    type_ = _type_from_key(key)
    if type_ is None:
        return column.type_sql
    return str(type_.compile(dialect=dialect))


def introspect(metadata: MetaData, adapter: DialectAdapter) -> SchemaSnapshot:
    """模型 → 快照（不连数据库）。类型按目标方言编译。"""
    tables: dict[str, TableSpec] = {}
    for table in metadata.sorted_tables:
        namespace = str(table.schema or table.info.get("module_schema") or "public")
        columns = tuple(
            ColumnSpec(
                name=column.name,
                type_sql=column.type.compile(dialect=adapter.dialect_cls()),
                nullable=bool(column.nullable),
                primary_key=bool(column.primary_key),
                default=_server_default(column),
                type_key=type_key(column.type),
            )
            for column in table.columns
        )
        indexes = tuple(
            IndexSpec(
                name=str(index.name),
                columns=tuple(column.name for column in index.columns),
                unique=bool(index.unique),
                where=_index_where(index),
            )
            for index in sorted(table.indexes, key=lambda item: str(item.name))
        )
        spec = TableSpec(
            namespace=namespace,
            name=table.name,
            columns=columns,
            indexes=indexes,
        )
        tables[spec.key] = spec
    return SchemaSnapshot(tables=tables)


def _index_where(index: Any) -> str | None:
    """部分索引的 WHERE 子句（仅 PG 声明；其他方言由适配器决定是否支持）。"""
    options = cast(dict[str, Any], index.dialect_options)
    pg_options = cast(dict[str, Any], options.get("postgresql") or {})
    where = pg_options.get("where")
    return None if where is None else str(where)


def _server_default(column: Any) -> str | None:
    default = getattr(column, "server_default", None)
    if default is None:
        return None
    arg = getattr(default, "arg", None)
    if arg is None:
        return None
    return str(getattr(arg, "text", arg))


def reflect(connection: Connection, adapter: DialectAdapter, expected: SchemaSnapshot) -> SchemaSnapshot:
    """数据库 → 快照；只反射 target 里出现过的表（忽略无关表）。"""
    inspector = inspect(connection)
    tables: dict[str, TableSpec] = {}
    for table in expected.tables.values():
        physical, schema_name = adapter.physical_location(table.namespace, table.name)
        if not inspector.has_table(physical, schema=schema_name):
            continue
        columns = tuple(
            ColumnSpec(
                name=column["name"],
                type_sql=str(column["type"]).lower(),
                nullable=bool(column.get("nullable", True)),
                primary_key=bool(column.get("primary_key", False)),
            )
            for column in inspector.get_columns(physical, schema=schema_name)
        )
        indexes = tuple(
            IndexSpec(
                name=str(index["name"]),
                columns=tuple(str(column) for column in index.get("column_names") or ()),
                unique=bool(index.get("unique", False)),
            )
            for index in inspector.get_indexes(physical, schema=schema_name)
            if index.get("name")
        )
        spec = TableSpec(namespace=table.namespace, name=table.name, columns=columns, indexes=indexes)
        tables[spec.key] = spec
    return SchemaSnapshot(tables=tables)
