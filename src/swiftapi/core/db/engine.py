"""数据库引擎生命周期（多方言）。

设计要点：
- 方言由 URL scheme 决定，池参数按方言给不同默认（SQLite 用 NullPool + WAL）；
- 只读副本按 `read_replica_urls` 建引擎，未配置时读请求回落主库；
- `Database.aclose()` 统一释放，交由容器/生命周期调用。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from swiftapi.config.settings import Settings
from swiftapi.core.observability.logging import SQL_LOGGER, get_logger


@dataclass
class Database:
    """引擎与会话工厂的持有者（单例）。"""

    engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    read_engines: list[AsyncEngine] = field(default_factory=list)
    _read_cursor: int = 0

    @property
    def dialect(self) -> str:
        return self.engine.dialect.name

    def read_engine(self) -> AsyncEngine:
        if not self.read_engines:
            return self.engine
        self._read_cursor = (self._read_cursor + 1) % len(self.read_engines)
        return self.read_engines[self._read_cursor]

    async def aclose(self) -> None:
        for engine in [self.engine, *self.read_engines]:
            await engine.dispose()


def _sqlite_pragmas(engine: AsyncEngine, *, wal: bool, busy_timeout_ms: int) -> None:
    @event.listens_for(engine.sync_engine, "connect")
    def _on_connect(dbapi_connection: Any, _record: Any) -> None:  # pragma: no cover - 驱动回调
        cursor = dbapi_connection.cursor()
        try:
            if wal:
                cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute(f"PRAGMA busy_timeout={busy_timeout_ms}")
        finally:
            cursor.close()


def _engine_kwargs(settings: Settings) -> dict[str, Any]:
    database = settings.database
    if database.dialect == "sqlite":
        return {
            "echo": database.echo,
            "poolclass": NullPool,
            "connect_args": {"timeout": database.sqlite.busy_timeout_ms / 1000},
        }
    return {
        "echo": database.echo,
        "pool_size": database.pool_size,
        "max_overflow": database.max_overflow,
        "pool_timeout": database.pool_timeout_s,
        "pool_recycle": database.pool_recycle_s,
        "pool_pre_ping": database.pool_pre_ping,
    }


def _install_sql_logging(engine: AsyncEngine, settings: Settings) -> None:
    """把执行过的 SQL 写到 `logs/sql.log`（由 `observability.log_sql` 控制）。

    只记语句、耗时、行数与参数个数——**不记参数值**，避免密码/手机号进日志。
    """
    if not settings.observability.log_sql:
        return
    logger = get_logger(SQL_LOGGER)
    limit = settings.observability.log_sql_max_chars

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def _before(conn, cursor, statement, parameters, context, executemany):  # type: ignore[no-untyped-def]
        conn.info["sql_started"] = time.perf_counter()

    @event.listens_for(engine.sync_engine, "after_cursor_execute")
    def _after(conn, cursor, statement, parameters, context, executemany):  # type: ignore[no-untyped-def]
        started = conn.info.pop("sql_started", None)
        duration_ms = round((time.perf_counter() - started) * 1000, 3) if started else None
        logger.info(
            "sql.execute",
            statement=statement[:limit],
            duration_ms=duration_ms,
            rowcount=getattr(cursor, "rowcount", None),
            param_count=len(parameters) if hasattr(parameters, "__len__") else None,
            dialect=engine.dialect.name,
        )


def create_engine_for(
    url: str,
    settings: Settings,
    *,
    connect_args: dict[str, Any] | None = None,
    pool_size: int | None = None,
) -> AsyncEngine:
    """按 URL 建引擎（租户库/schema 用）。

    传 `pool_size` 时使用租户口径（`tenant.pool_size_per_tenant`），避免每个租户
    都按主库池大小建连接。
    """
    from sqlalchemy.engine import make_url

    backend = make_url(url).get_backend_name()
    kwargs = _engine_kwargs(settings)
    if pool_size is not None and backend != "sqlite":
        kwargs["pool_size"] = pool_size
        kwargs["max_overflow"] = 0
    if connect_args:
        kwargs["connect_args"] = {**kwargs.get("connect_args", {}), **connect_args}
    engine = create_async_engine(url, **kwargs)
    _install_sql_logging(engine, settings)
    if backend == "sqlite":
        _sqlite_pragmas(
            engine,
            wal=settings.database.sqlite.wal,
            busy_timeout_ms=settings.database.sqlite.busy_timeout_ms,
        )
    return engine


def _make_engine(
    url: str, settings: Settings, *, connect_args: dict[str, Any] | None = None
) -> AsyncEngine:
    return create_engine_for(url, settings, connect_args=connect_args)


@event.listens_for(Session, "before_flush")
def _mark_orm_write(session: Session, _ctx: object, _instances: object) -> None:
    session.info["swiftapi_wrote"] = True


@event.listens_for(Session, "do_orm_execute")
def _mark_dml_write(state: object) -> None:
    if getattr(state, "is_insert", False) or getattr(state, "is_update", False) or getattr(state, "is_delete", False):
        state.session.info["swiftapi_wrote"] = True  # type: ignore[attr-defined]


def create_database(
    settings: Settings,
    *,
    url: str | None = None,
    connect_args: dict[str, Any] | None = None,
) -> Database:
    """构建引擎（不建立连接——连接在首次使用时才创建）。

    `url` / `connect_args` 用于租户独立库、schema search_path 等迁移场景。
    """
    engine = _make_engine(
        url or settings.database.url.get_secret_value(), settings, connect_args=connect_args
    )
    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
        info={"swiftapi_wrote": False},
    )
    read_engines = [
        _make_engine(url.get_secret_value(), settings) for url in settings.database.read_replica_urls
    ]
    return Database(engine=engine, session_factory=session_factory, read_engines=read_engines)


async def ping(database: Database) -> None:
    """就绪探针用：执行一次最轻量查询。"""
    async with database.engine.connect() as connection:
        await connection.execute(text("SELECT 1"))


def statement_timeout_sql(settings: Settings) -> str | None:
    """各方言的语句超时设置语句（用于连接初始化）。"""
    ms = settings.database.statement_timeout_ms
    if settings.database.dialect == "postgresql":
        return f"SET statement_timeout = {ms}"
    if settings.database.dialect == "mysql":
        return f"SET SESSION max_execution_time = {ms}"
    return None


__all__ = [
    "Database",
    "create_database",
    "create_engine_for",
    "ping",
    "statement_timeout_sql",
]
