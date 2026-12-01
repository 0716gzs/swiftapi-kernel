"""落盘日志：四路分流（app / access / crud / error）+ 轮转配置。"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy.orm import Mapped, mapped_column

from swiftapi.config.settings import Settings
from swiftapi.core.db.crud import CRUDBase
from swiftapi.core.db.engine import create_database
from swiftapi.core.observability.archive import LogArchiver
from swiftapi.core.observability.logging import configure_logging, get_logger
from swiftapi.db import BaseModel, ShortText, SoftDeleteMixin, TenantScopedModel, UUIDType


class _Thing(TenantScopedModel, SoftDeleteMixin):
    __tablename__ = "log_thing"
    __module_schema__ = "log"
    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(ShortText(32))


@pytest.fixture()
def log_settings(tmp_path: Path) -> Settings:
    return Settings(
        app={"env": "test"},
        # 必须隔离数据库：否则回落到默认 ./dev.db，测试里的 drop_all 会清空仓库根目录的本地库
        database={"url": f"sqlite+aiosqlite:///{tmp_path}/logging.db"},
        observability={
            "log_level": "DEBUG",
            "log_format": "json",
            "log_to_file": True,
            "log_dir": str(tmp_path / "logs"),
            "log_console": False,
        },
        docs={"enabled": False},
    )


@pytest.fixture()
def _restore_logging() -> Iterator[None]:
    root = logging.getLogger()
    saved_handlers = list(root.handlers)
    saved_level = root.level
    yield
    for handler in list(root.handlers):
        handler.close()
        root.removeHandler(handler)
    for handler in saved_handlers:
        root.addHandler(handler)
    root.setLevel(saved_level)


def _flush() -> None:
    for handler in logging.getLogger().handlers:
        handler.flush()


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.exists() else ""


def test_four_files_are_separated(log_settings: Settings, _restore_logging: None) -> None:
    configure_logging(log_settings)
    directory = Path(log_settings.observability.log_dir)

    get_logger("swiftapi.app").info("app.event", detail="x")
    get_logger("swiftapi.access").info("http.request", method="GET", status=200)
    get_logger("swiftapi.crud").info("crud.create", model="Thing")
    get_logger("swiftapi.app").error("app.boom", reason="db down")
    _flush()

    app_log = _read(directory / "app.log")
    access_log = _read(directory / "access.log")
    crud_log = _read(directory / "crud.log")
    error_log = _read(directory / "error.log")

    assert "app.event" in app_log
    assert "http.request" not in app_log, "访问日志必须单独成文件"
    assert "crud.create" not in app_log, "CRUD 日志必须单独成文件"

    assert "http.request" in access_log and "app.event" not in access_log
    assert "crud.create" in crud_log and "app.event" not in crud_log
    assert "app.boom" in error_log and "app.event" not in error_log


def test_log_rotation_settings_are_applied(log_settings: Settings, _restore_logging: None) -> None:
    configure_logging(log_settings)
    handlers = [h for h in logging.getLogger().handlers if isinstance(h, logging.handlers.RotatingFileHandler)]
    assert len(handlers) == 5  # app/access/crud/sql/error
    assert all(h.maxBytes == log_settings.observability.log_max_bytes for h in handlers)
    assert all(h.backupCount == log_settings.observability.log_backup_count for h in handlers)


def test_crud_writes_are_logged(log_settings: Settings, _restore_logging: None) -> None:
    import asyncio

    configure_logging(log_settings)

    async def scenario() -> None:
        database = create_database(log_settings)
        try:
            async with database.engine.begin() as connection:
                await connection.run_sync(BaseModel.metadata.drop_all)
                await connection.run_sync(BaseModel.metadata.create_all)
            crud = CRUDBase(_Thing)
            tenant = uuid.uuid4()
            async with database.session_factory() as session:
                row = await crud.create(session, {"name": "a"}, tenant_id=tenant)
                await crud.update(session, row, {"name": "b"})
                await crud.delete(session, row)
                await session.commit()
        finally:
            await database.aclose()

    asyncio.run(scenario())
    _flush()

    crud_log = _read(Path(log_settings.observability.log_dir) / "crud.log")
    assert "crud.create" in crud_log
    assert "crud.update" in crud_log
    assert "crud.soft_delete" in crud_log


def test_sql_logging_records_statements(tmp_path: Path, _restore_logging: None) -> None:
    import asyncio

    settings = Settings(
        app={"env": "test"},
        database={"url": f"sqlite+aiosqlite:///{tmp_path}/sql.db"},
        observability={
            "log_level": "DEBUG",
            "log_format": "json",
            "log_to_file": True,
            "log_dir": str(tmp_path / "logs"),
            "log_console": False,
            "log_sql": True,
        },
        docs={"enabled": False},
    )
    configure_logging(settings)

    async def scenario() -> None:
        database = create_database(settings)
        try:
            async with database.engine.begin() as connection:
                await connection.run_sync(BaseModel.metadata.create_all)
            async with database.session_factory() as session:
                await CRUDBase(_Thing).create(session, {"name": "sql"}, tenant_id=uuid.uuid4())
                await session.commit()
        finally:
            await database.aclose()

    asyncio.run(scenario())
    _flush()

    sql_log = _read(Path(settings.observability.log_dir) / "sql.log")
    assert "CREATE TABLE" in sql_log
    assert "INSERT INTO log_thing" in sql_log
    assert "duration_ms" in sql_log
    assert "sql.execute" in sql_log


def test_sql_logging_off_produces_no_file(tmp_path: Path, _restore_logging: None) -> None:
    settings = Settings(
        app={"env": "test"},
        database={"url": f"sqlite+aiosqlite:///{tmp_path}/nosql.db"},
        observability={"log_to_file": True, "log_dir": str(tmp_path / "logs"), "log_console": False},
        docs={"enabled": False},
    )
    configure_logging(settings)
    import asyncio

    async def scenario() -> None:
        database = create_database(settings)
        try:
            async with database.engine.begin() as connection:
                await connection.run_sync(BaseModel.metadata.create_all)
        finally:
            await database.aclose()

    asyncio.run(scenario())
    _flush()
    sql_log = Path(settings.observability.log_dir) / "sql.log"
    assert not sql_log.exists() or sql_log.read_text().strip() == ""


def test_file_logging_off_writes_nothing(tmp_path: Path, _restore_logging: None) -> None:
    settings = Settings(
        app={"env": "test"},
        observability={"log_to_file": False, "log_dir": str(tmp_path / "logs"), "log_console": False},
        docs={"enabled": False},
    )
    configure_logging(settings)
    get_logger("swiftapi.app").info("app.event")
    _flush()
    assert not (tmp_path / "logs").exists()


def test_archive_does_not_break_open_handlers(
    log_settings: Settings, _restore_logging: None
) -> None:
    """归档后日志必须还能继续写：unlink 打开的文件会让后续日志"消失"。"""
    configure_logging(log_settings)
    logger = get_logger("swiftapi.app")
    logger.info("before.archive")
    _flush()

    LogArchiver(log_settings).archive()
    logger.info("after.archive")
    _flush()

    app_log = _read(Path(log_settings.observability.log_dir) / "app.log")
    assert "after.archive" in app_log
