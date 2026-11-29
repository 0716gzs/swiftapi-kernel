"""异常 → `application/problem+json` 的唯一出口。

约定：
- 所有响应体都是 RFC 9457 结构；
- 500 绝不回显堆栈 / SQL / 主机名；
- 422 只回显字段路径与原因，**不回显原始输入值**。
"""

from __future__ import annotations

from typing import Any, Final

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from swiftapi.core.errors.base import AppError
from swiftapi.core.errors.codes import ErrorCode
from swiftapi.core.errors.problem import FieldError, build_problem
from swiftapi.core.observability.context import current

logger = structlog.get_logger(__name__)

PROBLEM_MEDIA_TYPE: Final[str] = "application/problem+json"

_STATUS_TO_CODE: Final[dict[int, ErrorCode]] = {
    400: ErrorCode.VALIDATION_ERROR,
    401: ErrorCode.UNAUTHENTICATED,
    403: ErrorCode.PERMISSION_DENIED,
    404: ErrorCode.NOT_FOUND,
    405: ErrorCode.METHOD_NOT_ALLOWED,
    409: ErrorCode.CONFLICT,
    413: ErrorCode.PAYLOAD_TOO_LARGE,
    415: ErrorCode.UNSUPPORTED_MEDIA_TYPE,
    422: ErrorCode.VALIDATION_ERROR,
    429: ErrorCode.RATE_LIMITED,
    501: ErrorCode.NOT_IMPLEMENTED,
    503: ErrorCode.DEPENDENCY_UNAVAILABLE,
    504: ErrorCode.TIMEOUT,
}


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
        status_code=payload["status"],
        content=payload,
        media_type=PROBLEM_MEDIA_TYPE,
        headers=headers,
    )


async def _app_error_handler(request: Request, exc: AppError) -> JSONResponse:
    ctx = current()
    if exc.status >= 500:
        logger.error(
            "app.error",
            code=str(exc.code),
            detail=exc.detail,
            path=request.url.path,
            trace_id=ctx.trace_id if ctx else None,
            exc_info=exc,
        )
    else:
        logger.info("app.rejected", code=str(exc.code), path=request.url.path)
    detail = exc.detail if exc.expose else "An unexpected error occurred"
    return problem_response(
        exc.code,
        detail=detail,
        headers=exc.headers or None,
        instance=request.url.path,
        status=exc.status,
    )


async def _validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    field_errors = [
        FieldError(
            loc=list(err.get("loc", ())),
            msg=str(err.get("msg", "invalid value")),
            type=str(err.get("type", "value_error")),
        )
        for err in exc.errors()
    ]
    logger.info(
        "request.invalid",
        path=request.url.path,
        fields=len(field_errors),
    )
    return problem_response(
        ErrorCode.VALIDATION_ERROR,
        detail=f"{len(field_errors)} field(s) failed validation",
        errors=field_errors,
        instance=request.url.path,
    )


async def _http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    code = _STATUS_TO_CODE.get(exc.status_code, ErrorCode.INTERNAL_ERROR)
    detail = exc.detail if isinstance(exc.detail, str) else None
    headers = dict(exc.headers or {})
    if exc.status_code == 405:
        headers.setdefault("Allow", "")
    response = problem_response(
        code,
        detail=detail,
        status=exc.status_code,
        headers=headers,
        instance=request.url.path,
    )
    return response


async def _unhandled_handler(request: Request, exc: Exception) -> JSONResponse:
    ctx = current()
    logger.error(
        "request.unhandled",
        path=request.url.path,
        method=request.method,
        trace_id=ctx.trace_id if ctx else None,
        exc_info=exc,
    )
    return problem_response(
        ErrorCode.INTERNAL_ERROR,
        detail="An unexpected error occurred",
        instance=request.url.path,
    )


def register_exception_handlers(app: FastAPI) -> None:
    # FastAPI 的 add_exception_handler 在类型上要求 (Request, Exception) -> Response
    app.add_exception_handler(AppError, _app_error_handler)  # type: ignore[arg-type]
    app.add_exception_handler(RequestValidationError, _validation_handler)  # type: ignore[arg-type]
    app.add_exception_handler(StarletteHTTPException, _http_exception_handler)  # type: ignore[arg-type]
    app.add_exception_handler(Exception, _unhandled_handler)


def _unused(_: Any) -> None:  # pragma: no cover - 保留类型导入
    return None
