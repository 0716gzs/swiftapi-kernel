"""方言适配器：把 PG / MySQL / SQLite 的差异收敛到唯一出口。

业务代码禁止出现 `if dialect == ...`；需要差异时问适配器要能力（capability）。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from enum import StrEnum
from typing import Any


class UnsupportedDialectError(RuntimeError):
    """连接串方言不在支持列表：启动期失败，不做"猜一个方言试试"。"""


class Capability(StrEnum):
    SKIP_LOCKED = "skip_locked"
    PARTIAL_INDEX = "partial_index"
    EXPRESSIVE_INDEX = "expressive_index"
    DDL_TRANSACTION = "ddl_transaction"
    ADVISORY_LOCK = "advisory_lock"
    NATIVE_UUID = "native_uuid"
    JSON_TYPE = "json_type"
    ARRAY = "array"
    UPSERT = "upsert"
    SCHEMA = "schema"
    CONCURRENT_INDEX = "concurrent_index"


class DialectAdapter(ABC):
    name: str
    capabilities: frozenset[Capability]

    # ---------------- 类型编译 ----------------

    @abstractmethod
    def dialect_cls(self) -> Any:
        """返回 SQLAlchemy 方言实例，用于把抽象类型编译成方言 SQL。"""

    # ---------------- 标识符 ----------------

    @property
    @abstractmethod
    def quote_char(self) -> str: ...

    @property
    @abstractmethod
    def namespace_separator(self) -> str: ...

    def quote(self, identifier: str) -> str:
        escaped = identifier.replace(self.quote_char, self.quote_char * 2)
        return f"{self.quote_char}{escaped}{self.quote_char}"

    def qualify(self, namespace: str, table: str) -> str:
        """模块级命名空间：PG 用 schema，MySQL/SQLite 用表前缀。"""
        if not namespace:
            return self.quote(table)
        if self.namespace_separator == ".":
            return f"{self.quote(namespace)}.{self.quote(table)}"
        return self.quote(f"{namespace}{self.namespace_separator}{table}")

    def physical_location(self, namespace: str, table: str) -> tuple[str, str | None]:
        """返回 (物理表名, schema)；MySQL/SQLite 用前缀，PG 用 schema。"""
        if not namespace:
            return table, None
        if self.namespace_separator == ".":
            return table, namespace
        return f"{namespace}{self.namespace_separator}{table}", None

    # ---------------- 能力 ----------------

    def has(self, capability: Capability) -> bool:
        return capability in self.capabilities

    @property
    def supports_ddl_transaction(self) -> bool:
        return self.has(Capability.DDL_TRANSACTION)

    # ---------------- 迁移辅助 ----------------

    @property
    def max_identifier_length(self) -> int:
        return 63

    def lock_sql(self, key: str) -> str | None:
        """迁移互斥锁；None 表示该方言没有可用的库级锁。"""
        return None

    def namespace_sql(self, namespace: str) -> str | None:
        """PG 需要 CREATE SCHEMA；MySQL/SQLite 用表前缀，返回 None。"""
        if not namespace or not self.has(Capability.SCHEMA):
            return None
        return f"CREATE SCHEMA IF NOT EXISTS {self.quote(namespace)}"

    @abstractmethod
    def create_index_sql(
        self, *, name: str, qualified_table: str, columns: list[str], unique: bool, where: str | None
    ) -> str: ...


__all__ = ["Capability", "DialectAdapter", "UnsupportedDialectError"]
