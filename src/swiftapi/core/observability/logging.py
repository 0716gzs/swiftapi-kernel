"""结构化日志：控制台 + 落盘（app / access / crud / error 四路分文件）。

设计：
- structlog 只做"结构化 + 上下文字段"，输出交给标准库 logging；
- 标准库 Handler 负责分流：靠 logger 名（`swiftapi.access` / `swiftapi.crud`）和级别；
- 落盘用 RotatingFileHandler，按大小滚动（`log_max_bytes` / `log_backup_count`）。

为什么分四个文件：排障时"看请求"和"看数据写入"是两种动作，
混在一个文件里会被 INFO 淹没。error.log 单独存在是为了 `tail -f` 时不被噪声打断。
"""

from __future__ import annotations

import contextlib
import logging
import logging.handlers
import sys
from pathlib import Path
from typing import Any

import orjson
import structlog

from swiftapi.config.settings import LogFormat, Settings

ACCESS_LOGGER = "swiftapi.access"
CRUD_LOGGER = "swiftapi.crud"
SQL_LOGGER = "swiftapi.sql"

_APP_FILE = "app.log"
_ACCESS_FILE = "access.log"
_CRUD_FILE = "crud.log"
_ERROR_FILE = "error.log"
_SQL_FILE = "sql.log"


class _MinLevel(logging.Filter):
    def __init__(self, level: int) -> None:
        super().__init__()
        self.level = level

    def filter(self, record: logging.LogRecord) -> bool:
        return record.levelno >= self.level


class _NamePrefix(logging.Filter):
    """只放行指定 logger（含子 logger），可选择排除。"""

    def __init__(self, prefix: str, *, exclude: bool = False) -> None:
        super().__init__()
        self.prefix = prefix
        self.exclude = exclude

    def filter(self, record: logging.LogRecord) -> bool:
        matched = record.name == self.prefix or record.name.startswith(f"{self.prefix}.")
        return not matched if self.exclude else matched


def _orjson_dumps(value: Any, **_kwargs: Any) -> str:
    return orjson.dumps(value, option=orjson.OPT_NON_STR_KEYS).decode()


def _inject_request_context(
    _logger: Any, _method: str, event_dict: dict[str, Any]
) -> dict[str, Any]:
    from swiftapi.core.observability.context import current

    ctx = current()
    if ctx is not None:
        event_dict.setdefault("trace_id", ctx.trace_id)
        event_dict.setdefault("request_id", ctx.request_id)
        event_dict.setdefault("span_id", ctx.span_id)
        if ctx.tenant_id:
            event_dict.setdefault("tenant_id", ctx.tenant_id)
        if ctx.user_id:
            event_dict.setdefault("user_id", ctx.user_id)
    return event_dict


def _shared_processors() -> list[Any]:
    return [
        structlog.contextvars.merge_contextvars,
        _inject_request_context,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]


def _formatter(settings: Settings, *, force_json: bool = False) -> structlog.stdlib.ProcessorFormatter:
    shared = _shared_processors()
    use_json = force_json or settings.observability.log_format is LogFormat.JSON
    if use_json:
        renderer: Any = structlog.processors.JSONRenderer(serializer=_orjson_dumps)
    else:
        renderer = structlog.dev.ConsoleRenderer(colors=sys.stdout.isatty())
    return structlog.stdlib.ProcessorFormatter(processor=renderer, foreign_pre_chain=shared)


def _rotating_handler(path: Path, settings: Settings, filters: list[logging.Filter]) -> logging.Handler:
    handler = logging.handlers.RotatingFileHandler(
        path,
        maxBytes=settings.observability.log_max_bytes,
        backupCount=settings.observability.log_backup_count,
        encoding="utf-8",
    )
    for item in filters:
        handler.addFilter(item)
    return handler


def configure_logging(settings: Settings) -> None:
    obs = settings.observability
    level = getattr(logging, obs.log_level)
    console_formatter = _formatter(settings)
    file_formatter = _formatter(settings, force_json=True)

    structlog.configure(
        processors=[*_shared_processors(), structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.make_filtering_bound_logger(level),
        # 不缓存 bound logger：重新 configure 后不会残留旧的过滤级别
        cache_logger_on_first_use=False,
    )

    root = logging.getLogger()
    for handler in list(root.handlers):
        root.removeHandler(handler)
        # 显式关闭：反复 configure（测试、热重载、多 app）不能靠 GC 收 FD
        with contextlib.suppress(Exception):
            handler.close()
    root.setLevel(level)

    if obs.log_console:
        console = logging.StreamHandler(sys.stdout)
        console.setFormatter(console_formatter)
        root.addHandler(console)

    if obs.log_to_file:
        directory = Path(obs.log_dir)
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:  # 目录不可写 → 只保留控制台，不因日志挂掉服务
            logging.getLogger(__name__).warning(
                "log.dir_unavailable", extra={"dir": str(directory), "error": str(exc)}
            )
            return

        # app.log：常规日志（排除 access/crud/uvicorn，它们各有去处）
        app_handler = _rotating_handler(
            directory / _APP_FILE,
            settings,
            [
                _MinLevel(logging.INFO),
                _NamePrefix(ACCESS_LOGGER, exclude=True),
                _NamePrefix(CRUD_LOGGER, exclude=True),
                _NamePrefix(SQL_LOGGER, exclude=True),
                _NamePrefix("uvicorn", exclude=True),
            ],
        )
        app_handler.setFormatter(file_formatter)

        error_handler = _rotating_handler(directory / _ERROR_FILE, settings, [_MinLevel(logging.ERROR)])
        error_handler.setFormatter(file_formatter)

        access_handler = _rotating_handler(directory / _ACCESS_FILE, settings, [_NamePrefix(ACCESS_LOGGER)])
        access_handler.setFormatter(file_formatter)

        crud_handler = _rotating_handler(directory / _CRUD_FILE, settings, [_NamePrefix(CRUD_LOGGER)])
        crud_handler.setFormatter(file_formatter)

        sql_handler = _rotating_handler(directory / _SQL_FILE, settings, [_NamePrefix(SQL_LOGGER)])
        sql_handler.setFormatter(file_formatter)

        for handler in (app_handler, error_handler, access_handler, crud_handler, sql_handler):
            root.addHandler(handler)

    logging.getLogger("uvicorn.access").disabled = True


def get_logger(name: str) -> Any:
    return structlog.get_logger(name)


__all__ = [
    "ACCESS_LOGGER",
    "CRUD_LOGGER",
    "SQL_LOGGER",
    "configure_logging",
    "get_logger",
]
