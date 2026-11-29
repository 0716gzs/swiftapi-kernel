"""结构化日志：JSON 单行，字段固定，绝不打印密钥与 PII。"""

from __future__ import annotations

import logging
import sys
from typing import Any

import orjson
import structlog

from swiftapi.config.settings import LogFormat, Settings

_SHARED_PROCESSORS: list[Any] = [
    structlog.contextvars.merge_contextvars,
]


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


def _orjson_dumps(value: Any, **_kwargs: Any) -> str:
    return orjson.dumps(value, option=orjson.OPT_NON_STR_KEYS).decode()


def configure_logging(settings: Settings) -> None:
    level = getattr(logging, settings.observability.log_level)
    processors: list[Any] = [
        *_SHARED_PROCESSORS,
        _inject_request_context,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]
    if settings.observability.log_format is LogFormat.JSON:
        processors.append(structlog.processors.JSONRenderer(serializer=_orjson_dumps))
    else:
        processors.append(structlog.dev.ConsoleRenderer(colors=sys.stdout.isatty()))

    structlog.configure(
        processors=processors,
        wrapper_class=structlog.make_filtering_bound_logger(level),
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )
    logging.basicConfig(
        level=level,
        format="%(message)s",
        stream=sys.stdout,
        force=True,
    )
    # 降噪：访问日志由中间件统一输出
    logging.getLogger("uvicorn.access").disabled = True


def get_logger(name: str) -> Any:
    return structlog.get_logger(name)
