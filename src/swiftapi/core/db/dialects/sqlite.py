"""SQLite：Tier 3，单写者，无 SKIP LOCKED / 无并发建索引。"""

from __future__ import annotations

from typing import Any

from sqlalchemy.dialects.sqlite import dialect as sqlite_dialect

from swiftapi.core.db.dialects.base import Capability, DialectAdapter


class SQLiteAdapter(DialectAdapter):
    name = "sqlite"
    quote_char = '"'
    namespace_separator = "__"
    capabilities = frozenset(
        {
            Capability.PARTIAL_INDEX,
            Capability.EXPRESSIVE_INDEX,
            Capability.DDL_TRANSACTION,
            Capability.UPSERT,
        }
    )

    @property
    def current_timestamp_sql(self) -> str:
        return "CURRENT_TIMESTAMP"

    def dialect_cls(self) -> Any:
        return sqlite_dialect()

    @property
    def max_identifier_length(self) -> int:
        return 255

    def lock_sql(self, key: str) -> str | None:
        return None  # 无库级锁：迁移由单实例 + 文件锁保证

    def create_index_sql(
        self, *, name: str, qualified_table: str, columns: list[str], unique: bool, where: str | None
    ) -> str:
        unique_sql = "UNIQUE " if unique else ""
        target = ", ".join(self.quote(column) for column in columns)
        sql = f"CREATE {unique_sql}INDEX {self.quote(name)} ON {qualified_table} ({target})"
        if where:
            sql += f" WHERE {where}"
        return sql
