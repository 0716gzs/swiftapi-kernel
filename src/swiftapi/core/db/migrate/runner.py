"""迁移执行器：加锁 → 校验 → 反射 → diff → 执行 → 记录。

不变量：
1. 已应用的迁移文件被修改（checksum 不符）→ 拒绝执行；
2. 破坏性变更默认拒绝，必须显式 `--allow-destructive`；
3. 每次只执行"当前库 → 目标快照"的差量，天然幂等。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from swiftapi.core.db.dialects.base import DialectAdapter
from swiftapi.core.db.engine import Database
from swiftapi.core.db.migrate.ddl import Statement, diff
from swiftapi.core.db.migrate.render import Revision
from swiftapi.core.db.migrate.schema import reflect

HISTORY_NAMESPACE = "platform"
HISTORY_TABLE = "schema_migrations"


class MigrationError(RuntimeError):
    """迁移失败基类。"""


class MigrationChecksumMismatch(MigrationError):
    pass


class MigrationDestructive(MigrationError):
    pass


@dataclass(frozen=True, slots=True)
class AppliedRevision:
    revision: str
    checksum: str
    message: str
    applied_at: str


class MigrationRunner:
    def __init__(self, database: Database, adapter: DialectAdapter) -> None:
        self.database = database
        self.adapter = adapter
        self._history_qualified = adapter.qualify(HISTORY_NAMESPACE, HISTORY_TABLE)

    async def ensure_namespaces(self, namespaces: set[str]) -> None:
        async with self.database.engine.begin() as connection:
            for namespace in sorted(namespaces):
                statement = self.adapter.namespace_sql(namespace)
                if statement:
                    await connection.exec_driver_sql(statement)

    async def ensure_history(self) -> None:
        await self.ensure_namespaces({HISTORY_NAMESPACE})
        # 表名来自适配器的 quote()（受控常量），不是用户输入
        sql = (
            f"CREATE TABLE IF NOT EXISTS {self._history_qualified} ("  # nosec B608
            "revision VARCHAR(64) PRIMARY KEY, "
            "checksum VARCHAR(64) NOT NULL, "
            "message VARCHAR(255) NOT NULL, "
            "applied_at VARCHAR(32) NOT NULL)"
        )
        async with self.database.engine.begin() as connection:
            await connection.exec_driver_sql(sql)

    async def applied(self) -> list[AppliedRevision]:
        sql = (
            f"SELECT revision, checksum, message, applied_at FROM {self._history_qualified}"  # nosec B608
        )
        async with self.database.engine.connect() as connection:
            result = await connection.exec_driver_sql(sql)
            rows = [tuple(row) for row in result.fetchall()]
        return [AppliedRevision(*row) for row in rows]

    async def upgrade(
        self,
        chain: list[Revision],
        *,
        allow_destructive: bool = False,
        dry_run: bool = False,
    ) -> list[Statement]:
        await self.ensure_history()
        applied = {item.revision: item.checksum for item in await self.applied()}

        for revision in chain:
            recorded = applied.get(revision.revision)
            if recorded is not None and recorded != revision.checksum:
                raise MigrationChecksumMismatch(
                    f"迁移 {revision.revision} 已应用但文件被修改（checksum {recorded} ≠ {revision.checksum}）"
                )

        executed: list[Statement] = []
        pending = [revision for revision in chain if revision.revision not in applied]
        for revision in pending:
            statements = await self._statements_for(revision)
            destructive = [statement for statement in statements if statement.destructive]
            if destructive and not allow_destructive:
                joined = "\n".join(f"  - {item.description}" for item in destructive)
                raise MigrationDestructive(
                    f"迁移 {revision.revision} 包含破坏性变更，需 --allow-destructive：\n{joined}"
                )
            if dry_run:
                executed.extend(statements)
                continue
            await self._execute(revision, statements)
            executed.extend(statements)
        return executed

    async def _statements_for(self, revision: Revision) -> list[Statement]:
        async with self.database.engine.connect() as connection:
            live = await connection.run_sync(
                lambda sync_connection: reflect(sync_connection, self.adapter, revision.target)
            )
        return diff(live, revision.target, self.adapter)

    async def _execute(self, revision: Revision, statements: list[Statement]) -> None:
        await self.ensure_namespaces({table.namespace for table in revision.target.tables.values()})
        async with self.database.engine.begin() as connection:
            for statement in statements:
                await connection.exec_driver_sql(statement.sql)
            await self._record(connection, revision)

    async def _record(self, connection: Any, revision: Revision) -> None:
        from sqlalchemy import text

        # 表名是受控常量；迁移说明是用户输入，必须走绑定参数而不是拼字符串
        sql = text(
            f"INSERT INTO {self._history_qualified} "  # nosec B608 - 表名受控，值走绑定参数
            "(revision, checksum, message, applied_at) "
            "VALUES (:revision, :checksum, :message, :applied_at)"
        )
        await connection.execute(
            sql,
            {
                "revision": revision.revision,
                "checksum": revision.checksum,
                "message": revision.message[:250],
                "applied_at": datetime.now(UTC).isoformat(),
            },
        )


def describe(statements: list[Statement]) -> str:
    return "\n".join(f"[{'DESTRUCTIVE' if s.destructive else 'OK'}] {s.sql}" for s in statements)


__all__ = [
    "AppliedRevision",
    "MigrationChecksumMismatch",
    "MigrationDestructive",
    "MigrationError",
    "MigrationRunner",
    "describe",
]
