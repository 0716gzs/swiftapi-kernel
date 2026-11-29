"""全局常量：错误文档基址、默认租户、分页与超时预算。

放在这里而不是散落在各处，是为了让"同一个数字只有一处定义"。
"""

from __future__ import annotations

from typing import Final
from uuid import UUID

# 错误文档基址（RFC 9457 的 type 字段）
PROBLEM_TYPE_BASE: Final[str] = "https://errors.swiftapi.dev"

# 多租户关闭时使用的默认租户（保留列，保证开关可逆）
DEFAULT_TENANT_ID: Final[UUID] = UUID("00000000-0000-0000-0000-000000000000")

# 分页
DEFAULT_PAGE_SIZE: Final[int] = 20
MAX_PAGE_SIZE: Final[int] = 100

# 请求头
REQUEST_ID_HEADER: Final[str] = "x-request-id"
TRACE_ID_HEADER: Final[str] = "x-trace-id"
TRACEPARENT_HEADER: Final[str] = "traceparent"
TENANT_HEADER: Final[str] = "x-tenant-id"

# 超时预算（秒），顺序必须严格递减：请求 > 语句 > 出站
BUDGET_REQUEST_S: Final[float] = 5.0
BUDGET_STATEMENT_S: Final[float] = 2.0
BUDGET_OUTBOUND_S: Final[float] = 1.0

# 支持的数据库 scheme（方言由 scheme 推断，不设第二个真相）
SUPPORTED_DB_SCHEMES: Final[tuple[str, ...]] = ("postgresql", "mysql", "sqlite")

# 默认问题文档标题
PROBLEM_TITLES: Final[dict[int, str]] = {
    400: "Bad Request",
    401: "Unauthorized",
    403: "Forbidden",
    404: "Not Found",
    405: "Method Not Allowed",
    409: "Conflict",
    413: "Payload Too Large",
    415: "Unsupported Media Type",
    422: "Request validation failed",
    429: "Too Many Requests",
    500: "Internal Server Error",
    501: "Not Implemented",
    503: "Service Unavailable",
    504: "Gateway Timeout",
}
