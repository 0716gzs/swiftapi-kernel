"""PostgreSQL：Tier 1，全能力。"""

from __future__ import annotations

from typing import Any

from sqlalchemy.dialects.postgresql import dialect as pg_dialect

from swiftapi.core.db.dialects.base import Capability, DialectAdapter


class PostgresAdapter(DialectAdapter):
    name = "postgresql"
    quote_char = '"'
    namespace_separator = "."
    capabilities = frozenset(
        {
            Capability.SKIP_LOCKED,
            Capability.PARTIAL_INDEX,
            Capability.EXPRESSIVE_INDEX,
            Capability.DDL_TRANSACTION,
            Capability.ADVISORY_LOCK,
            Capability.NATIVE_UUID,
            Capability.JSON_TYPE,
            Capability.ARRAY,
            Capability.UPSERT,
            Capability.SCHEMA,
            Capability.CONCURRENT_INDEX,
        }
    )

    def dialect_cls(self) -> Any:
        return pg_dialect()  # type: ignore[no-untyped-call]

    @property
    def max_identifier_length(self) -> int:
        return 63

    def lock_sql(self, key: str) -> str | None:
        # 64-bit 哈希避免超长 key 报错
        return f"SELECT pg_advisory_lock(hashtext({self.quote(key)}))"

    def create_index_sql(
        self, *, name: str, qualified_table: str, columns: list[str], unique: bool, where: str | None
    ) -> str:
        unique_sql = "UNIQUE " if unique else ""
        target = ", ".join(self.quote(column) for column in columns)
        sql = f"CREATE {unique_sql}INDEX {self.quote(name)} ON {qualified_table} ({target})"
        if where:
            sql += f" WHERE {where}"
        return sql
