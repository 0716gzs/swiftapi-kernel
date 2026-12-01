"""DDL 生成与结构 diff（确定性：同一快照必产出同一批语句）。"""

from __future__ import annotations

from dataclasses import dataclass

from swiftapi.core.db.dialects.base import DialectAdapter
from swiftapi.core.db.migrate.schema import (
    ColumnSpec,
    IndexSpec,
    SchemaSnapshot,
    TableSpec,
    type_sql_for,
)


class MigrationUnsupported(RuntimeError):
    """当前方言不支持自动生成该变更：必须手写迁移。"""


@dataclass(frozen=True, slots=True)
class Statement:
    sql: str
    description: str
    destructive: bool = False


def _qualified(table: TableSpec, adapter: DialectAdapter) -> str:
    return adapter.qualify(table.namespace, table.name)


def _normalized_default(default: str | None, adapter: DialectAdapter) -> str | None:
    if not default:
        return None
    lowered = default.lower()
    if "now()" in lowered or "current_timestamp" in lowered:
        return adapter.current_timestamp_sql
    return default


def _column_sql(column: ColumnSpec, adapter: DialectAdapter) -> str:
    sql = f"{adapter.quote(column.name)} {type_sql_for(column, adapter.dialect_cls())}"
    default = _normalized_default(column.default, adapter)
    if default:
        sql += f" DEFAULT {default}"
    if not column.nullable and not column.primary_key:
        sql += " NOT NULL"
    return sql


def create_table(table: TableSpec, adapter: DialectAdapter) -> list[Statement]:
    columns = ",\n  ".join(_column_sql(column, adapter) for column in table.columns)
    primary_key = table.primary_key
    pk_sql = (
        f",\n  PRIMARY KEY ({', '.join(adapter.quote(name) for name in primary_key)})"
        if primary_key
        else ""
    )
    statements = [
        Statement(
            sql=f"CREATE TABLE {_qualified(table, adapter)} (\n  {columns}{pk_sql}\n)",
            description=f"建表 {table.key}",
        )
    ]
    statements.extend(create_index(table, index, adapter) for index in table.indexes)
    return statements


def create_index(table: TableSpec, index: IndexSpec, adapter: DialectAdapter) -> Statement:
    return Statement(
        sql=adapter.create_index_sql(
            name=index.name,
            qualified_table=_qualified(table, adapter),
            columns=list(index.columns),
            unique=index.unique,
            where=index.where,
        ),
        description=f"建索引 {index.name}",
    )


def drop_index(table: TableSpec, index: IndexSpec, adapter: DialectAdapter) -> Statement:
    return Statement(
        sql=f"DROP INDEX {adapter.quote(index.name)}",
        description=f"删索引 {index.name}",
        destructive=True,
    )


def add_column(table: TableSpec, column: ColumnSpec, adapter: DialectAdapter) -> Statement:
    return Statement(
        sql=f"ALTER TABLE {_qualified(table, adapter)} ADD COLUMN {_column_sql(column, adapter)}",
        description=f"加列 {table.key}.{column.name}",
    )


def drop_column(table: TableSpec, column: ColumnSpec, adapter: DialectAdapter) -> Statement:
    if adapter.name == "sqlite":
        raise MigrationUnsupported(
            f"SQLite 不支持 DROP COLUMN（{table.key}.{column.name}）：请改用 batch 重建（规划中）或手写迁移"
        )
    return Statement(
        sql=f"ALTER TABLE {_qualified(table, adapter)} DROP COLUMN {adapter.quote(column.name)}",
        description=f"删列 {table.key}.{column.name}",
        destructive=True,
    )


def _column_changes(existing: TableSpec, table: TableSpec, adapter: DialectAdapter) -> list[Statement]:
    statements: list[Statement] = []
    existing_columns = {column.name: column for column in existing.columns}
    target_columns = {column.name: column for column in table.columns}

    for column in table.columns:
        previous = existing_columns.get(column.name)
        if previous is None:
            statements.append(add_column(table, column, adapter))
        elif type_sql_for(previous, adapter.dialect_cls()).lower() != type_sql_for(
            column, adapter.dialect_cls()
        ).lower():
            raise MigrationUnsupported(
                f"列类型变更需要手写迁移：{table.key}.{column.name} "
                f"{type_sql_for(previous, adapter.dialect_cls())} → "
                f"{type_sql_for(column, adapter.dialect_cls())}"
            )
    for column in existing.columns:
        if column.name not in target_columns:
            statements.append(drop_column(table, column, adapter))
    return statements


def _index_changes(existing: TableSpec, table: TableSpec, adapter: DialectAdapter) -> list[Statement]:
    statements: list[Statement] = []
    existing_indexes = {index.name: index for index in existing.indexes}
    target_indexes = {index.name: index for index in table.indexes}

    for name, index in sorted(target_indexes.items()):
        previous = existing_indexes.get(name)
        if previous is None:
            statements.append(create_index(table, index, adapter))
        elif previous != index:
            statements.append(drop_index(table, previous, adapter))
            statements.append(create_index(table, index, adapter))
    for name, index in sorted(existing_indexes.items()):
        if name not in target_indexes:
            statements.append(drop_index(table, index, adapter))
    return statements


def diff(current: SchemaSnapshot, target: SchemaSnapshot, adapter: DialectAdapter) -> list[Statement]:
    """确定性 diff：新建表 → 列变更 → 索引变更。"""
    statements: list[Statement] = []
    for key, table in sorted(target.tables.items()):
        if key not in current.tables:
            statements.extend(create_table(table, adapter))
    for key, table in sorted(target.tables.items()):
        existing = current.tables.get(key)
        if existing is None:
            continue
        statements.extend(_column_changes(existing, table, adapter))
        statements.extend(_index_changes(existing, table, adapter))
    return statements
