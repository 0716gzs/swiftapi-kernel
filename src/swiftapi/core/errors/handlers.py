"""异常 → `application/problem+json` 的唯一出口。

约定：
- 所有错误响应都是 RFC 9457 结构，且都带 `trace_id`；
- 500 绝不回显堆栈 / SQL / 主机名；
- 422 只回显字段路径与原因，**不回显原始输入值**。
"""

from __future__ import annotations

from typing import Any, Final, Protocol

import structlog
from sqlalchemy.exc import DBAPIError as _DatabaseError
from sqlalchemy.exc import IntegrityError as _IntegrityError

from swiftapi.core.errors.base import AppError
from swiftapi.core.errors.codes import ErrorCode
from swiftapi.core.errors.problem import FieldError, build_problem
from swiftapi.core.errors.validation import RequestValidationError
from swiftapi.core.http.request import Request
from swiftapi.core.http.responses import JSONResponse, Response
from swiftapi.core.observability.context import current

logger = structlog.get_logger(__name__)

PROBLEM_MEDIA_TYPE: Final[str] = "application/problem+json"


def problem_response(
    code: ErrorCode,
    *,
    detail: str | None = None,
    status: int | None = None,
    headers: dict[str, str] | None = None,
    errors: list[FieldError] | None = None,
    instance: str | None = None,
) -> JSONResponse:
    ctx = current()
    payload = build_problem(
        code,
        detail=detail,
        instance=instance,
        trace_id=ctx.trace_id if ctx else None,
        errors=errors,
        status=status,
    )
    return JSONResponse(
        payload,
        status_code=int(payload["status"]),
        headers=headers,
        media_type=PROBLEM_MEDIA_TYPE,
    )


async def integrity_error_handler(request: Request, exc: BaseException) -> Response:
    """唯一约束/外键冲突 → 409，而不是 503。

    这类是"客户端数据冲突"，不是数据库不可用；细节（含 SQL/参数）只进日志。
    """
    logger.warning(
        "db.integrity_error",
        error=type(exc).__name__,
        path=request.path,
    )
    return problem_response(
        ErrorCode.CONFLICT,
        detail="数据冲突：唯一约束或关联记录不满足",
        instance=request.path,
    )


async def database_error_handler(request: Request, exc: BaseException) -> Response:
    """数据库不可用 → 503，而不是 500。

    绝不能回显 `str(exc)`：SQLAlchemy 的异常文本里带完整 SQL 和参数值。
    """
    logger.error(
        "db.unavailable",
        error=type(exc).__name__,
        path=request.path,
        exc_info=exc,
    )
    return problem_response(
        ErrorCode.DEPENDENCY_UNAVAILABLE,
        detail="数据库暂不可用，请稍后重试",
        instance=request.path,
    )


async def app_error_handler(request: Request, exc: BaseException) -> Response:
    assert isinstance(exc, AppError)
    ctx = current()
    if exc.status >= 500:
        logger.error(
            "app.error",
            code=str(exc.code),
            detail=exc.detail,
            path=request.path,
            trace_id=ctx.trace_id if ctx else None,
            exc_info=exc,
        )
    else:
        logger.info("app.rejected", code=str(exc.code), path=request.path)
    detail = exc.detail if exc.expose else "An unexpected error occurred"
    return problem_response(
        exc.code,
        detail=detail,
        headers=exc.headers or None,
        instance=request.path,
        status=exc.status,
    )


async def validation_handler(request: Request, exc: BaseException) -> Response:
    assert isinstance(exc, RequestValidationError)
    logger.info("request.invalid", path=request.path, fields=len(exc.errors))
    return problem_response(
        ErrorCode.VALIDATION_ERROR,
        detail=f"{len(exc.errors)} field(s) failed validation",
        errors=exc.errors,
        instance=request.path,
    )


async def unhandled_handler(request: Request, exc: BaseException) -> Response:
    ctx = current()
    logger.error(
        "request.unhandled",
        path=request.path,
        method=request.method,
        trace_id=ctx.trace_id if ctx else None,
        exc_info=exc,
    )
    return problem_response(
        ErrorCode.INTERNAL_ERROR,
        detail="An unexpected error occurred",
        instance=request.path,
    )


class _ExceptionHandlerHost(Protocol):
    def add_exception_handler(self, exc_type: type[BaseException], handler: Any) -> None: ...


def register_exception_handlers(app: _ExceptionHandlerHost) -> None:
    """注册顺序即匹配顺序：越具体的类型越靠前，Exception 兜底最后。"""
    app.add_exception_handler(RequestValidationError, validation_handler)
    app.add_exception_handler(AppError, app_error_handler)
    # 顺序敏感：isinstance 按注册顺序匹配，IntegrityError 必须先于 DBAPIError
    app.add_exception_handler(_IntegrityError, integrity_error_handler)
    app.add_exception_handler(_DatabaseError, database_error_handler)
    # asyncpg 在"连不上"时直接抛 ConnectionRefusedError（不是 DBAPIError）
    app.add_exception_handler(ConnectionError, database_error_handler)
    app.add_exception_handler(Exception, unhandled_handler)
