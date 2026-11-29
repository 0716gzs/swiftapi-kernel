"""按方言取适配器：唯一的选择入口。"""

from __future__ import annotations

from swiftapi.core.db.dialects.base import Capability, DialectAdapter, UnsupportedDialectError
from swiftapi.core.db.dialects.mysql import MySQLAdapter
from swiftapi.core.db.dialects.pg import PostgresAdapter
from swiftapi.core.db.dialects.sqlite import SQLiteAdapter

_ADAPTERS: dict[str, DialectAdapter] = {
    "postgresql": PostgresAdapter(),
    "mysql": MySQLAdapter(),
    "sqlite": SQLiteAdapter(),
}


def get_adapter(dialect: str) -> DialectAdapter:
    try:
        return _ADAPTERS[dialect]
    except KeyError as exc:
        raise UnsupportedDialectError(
            f"不支持的数据库方言: {dialect!r}；仅支持 {sorted(_ADAPTERS)}"
        ) from exc


def capabilities_of(dialect: str) -> frozenset[Capability]:
    return get_adapter(dialect).capabilities


__all__ = ["capabilities_of", "get_adapter"]
