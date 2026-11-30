"""方言适配器：能力矩阵、命名空间、DDL 片段（纯函数，三方言全覆盖）。"""

from __future__ import annotations

import pytest

from swiftapi.core.db.dialects import Capability, UnsupportedDialectError, get_adapter


@pytest.mark.parametrize(
    ("dialect", "qualified", "schema_sql", "timestamp"),
    [
        ("postgresql", '"user"', None, "now()"),
        ("mysql", "`user`", None, "CURRENT_TIMESTAMP(6)"),
        ("sqlite", '"user"', None, "CURRENT_TIMESTAMP"),
    ],
)
def test_qualify_is_physical_table_name(dialect, qualified, schema_sql, timestamp) -> None:
    adapter = get_adapter(dialect)
    assert adapter.qualify("users", "user") == qualified
    assert adapter.namespace_sql("users") == schema_sql
    assert adapter.current_timestamp_sql == timestamp
    assert adapter.physical_location("users", "user") == ("user", None)


def test_capability_matrix_differs() -> None:
    pg, my, lite = get_adapter("postgresql"), get_adapter("mysql"), get_adapter("sqlite")
    assert pg.has(Capability.SKIP_LOCKED) and not lite.has(Capability.SKIP_LOCKED)
    assert pg.has(Capability.ADVISORY_LOCK) and not lite.has(Capability.ADVISORY_LOCK)
    assert my.supports_ddl_transaction is False
    assert pg.supports_ddl_transaction is True


def test_lock_sql() -> None:
    assert "pg_advisory_lock" in (get_adapter("postgresql").lock_sql("migrate") or "")
    assert "GET_LOCK" in (get_adapter("mysql").lock_sql("migrate") or "")
    assert get_adapter("sqlite").lock_sql("migrate") is None


def test_create_index_sql_supports_partial_only_where_available() -> None:
    kwargs = {
        "name": "ix",
        "qualified_table": '"user"',
        "columns": ["email"],
        "unique": True,
        "where": "deleted_at IS NULL",
    }
    pg_sql = get_adapter("postgresql").create_index_sql(**kwargs)
    assert "UNIQUE" in pg_sql and "WHERE deleted_at IS NULL" in pg_sql

    sqlite_sql = get_adapter("sqlite").create_index_sql(**kwargs)
    assert "WHERE deleted_at IS NULL" in sqlite_sql

    with pytest.raises(NotImplementedError):
        get_adapter("mysql").create_index_sql(**kwargs)


def test_max_identifier_length() -> None:
    assert get_adapter("postgresql").max_identifier_length == 63
    assert get_adapter("mysql").max_identifier_length == 64


def test_unknown_dialect_rejected() -> None:
    with pytest.raises(UnsupportedDialectError):
        get_adapter("oracle")


def test_dialect_cls_compiles_types() -> None:
    from sqlalchemy import Column, MetaData, Table

    from swiftapi.db import ShortText

    table = Table("t", MetaData(), Column("name", ShortText(32)))
    column = table.c.name
    for dialect in ("postgresql", "mysql", "sqlite"):
        assert "VARCHAR(32)" in str(column.type.compile(dialect=get_adapter(dialect).dialect_cls())).upper()
