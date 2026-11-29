"""结构快照：模型的"可比较表示"。

迁移引擎只认这个快照——模型是唯一真相，DDL 由快照 diff 得出。
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Any, cast

from sqlalchemy import MetaData
from sqlalchemy.engine import Connection
from sqlalchemy.inspection import inspect

from swiftapi.core.db.dialects.base import DialectAdapter


@dataclass(frozen=True, slots=True)
class ColumnSpec:
    name: str
    type_sql: str
    nullable: bool
    primary_key: bool = False
    default: str | None = None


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
