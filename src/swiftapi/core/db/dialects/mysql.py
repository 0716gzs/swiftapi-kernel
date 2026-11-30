"""MySQL 8：Tier 2，无部分索引/数组/原生 UUID，DDL 隐式提交。"""

from __future__ import annotations

from typing import Any

from sqlalchemy.dialects.mysql import dialect as mysql_dialect

from swiftapi.core.db.dialects.base import Capability, DialectAdapter


class MySQLAdapter(DialectAdapter):
    name = "mysql"
    quote_char = "`"
    namespace_separator = "__"
    capabilities = frozenset(
        {
            Capability.SKIP_LOCKED,
            Capability.EXPRESSIVE_INDEX,
            Capability.ADVISORY_LOCK,
            Capability.JSON_TYPE,
            Capability.UPSERT,
        }
    )

    @property
    def current_timestamp_sql(self) -> str:
        return "CURRENT_TIMESTAMP(6)"

    def dialect_cls(self) -> Any:
        return mysql_dialect()

    @property
    def max_identifier_length(self) -> int:
        return 64

    def lock_sql(self, key: str) -> str | None:
        return f"SELECT GET_LOCK({self.quote(key)}, 30)"

    def create_index_sql(
        self, *, name: str, qualified_table: str, columns: list[str], unique: bool, where: str | None
    ) -> str:
        if where:
            raise NotImplementedError("MySQL 不支持部分索引；请改写为生成列 + 唯一索引（架构文档 §16.3）")
        unique_sql = "UNIQUE " if unique else ""
        target = ", ".join(self.quote(column) for column in columns)
        return f"CREATE {unique_sql}INDEX {self.quote(name)} ON {qualified_table} ({target})"
