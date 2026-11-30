"""错误码注册表：全项目唯一的 code 来源。

规则（架构文档 §23）：
1. 命名 `<DOMAIN>_<REASON>`，大写下划线；
2. 每个 code 绑定 HTTP 状态、标题、错误文档 slug；
3. 业务模块只能引用这里的枚举，禁止硬编码字符串。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from swiftapi.config.constants import PROBLEM_TYPE_BASE


class ErrorCode(StrEnum):
    # ---- 平台通用 ----
    VALIDATION_ERROR = "VALIDATION_ERROR"
    UNAUTHENTICATED = "UNAUTHENTICATED"
    TOKEN_EXPIRED = "TOKEN_EXPIRED"
    PERMISSION_DENIED = "PERMISSION_DENIED"
    NOT_FOUND = "NOT_FOUND"
    METHOD_NOT_ALLOWED = "METHOD_NOT_ALLOWED"
    CONFLICT = "CONFLICT"
    VERSION_CONFLICT = "VERSION_CONFLICT"
    IDEMPOTENCY_KEY_REUSED = "IDEMPOTENCY_KEY_REUSED"
    IDEMPOTENCY_IN_PROGRESS = "IDEMPOTENCY_IN_PROGRESS"
    UPLOAD_REJECTED = "UPLOAD_REJECTED"
    PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"
    UNSUPPORTED_MEDIA_TYPE = "UNSUPPORTED_MEDIA_TYPE"
    RATE_LIMITED = "RATE_LIMITED"
    INTERNAL_ERROR = "INTERNAL_ERROR"
    NOT_IMPLEMENTED = "NOT_IMPLEMENTED"
    DEPENDENCY_UNAVAILABLE = "DEPENDENCY_UNAVAILABLE"
    CIRCUIT_OPEN = "CIRCUIT_OPEN"
    SERVICE_DRAINING = "SERVICE_DRAINING"
    TIMEOUT = "TIMEOUT"
    BACKEND_UNAVAILABLE = "BACKEND_UNAVAILABLE"
    SCHEMA_OUT_OF_DATE = "SCHEMA_OUT_OF_DATE"

    # ---- 多租户 ----
    TENANT_REQUIRED = "TENANT_REQUIRED"
    TENANT_NOT_FOUND = "TENANT_NOT_FOUND"
    TENANT_MISMATCH = "TENANT_MISMATCH"
    TENANT_SUSPENDED = "TENANT_SUSPENDED"
    TENANT_NOT_READY = "TENANT_NOT_READY"
    TENANT_QUOTA_EXCEEDED = "TENANT_QUOTA_EXCEEDED"
    TENANT_CROSS_ACCESS = "TENANT_CROSS_ACCESS"

    # ---- 用户域（示例模块） ----
    USER_NOT_FOUND = "USER_NOT_FOUND"
    USER_EMAIL_TAKEN = "USER_EMAIL_TAKEN"
    USER_DISABLED = "USER_DISABLED"
    USER_WEAK_PASSWORD = "USER_WEAK_PASSWORD"
    USER_CANNOT_DELETE_SELF = "USER_CANNOT_DELETE_SELF"


@dataclass(frozen=True, slots=True)
class ProblemSpec:
    status: int
    title: str
    slug: str

    @property
    def type_uri(self) -> str:
        return f"{PROBLEM_TYPE_BASE}/{self.slug}"


_SPECS: Final[tuple[tuple[ErrorCode, int, str, str], ...]] = (
    (ErrorCode.VALIDATION_ERROR, 422, "Request validation failed", "validation"),
    (ErrorCode.UNAUTHENTICATED, 401, "Authentication required", "unauthenticated"),
    (ErrorCode.TOKEN_EXPIRED, 401, "Token expired", "token-expired"),
    (ErrorCode.PERMISSION_DENIED, 403, "Permission denied", "permission-denied"),
    (ErrorCode.NOT_FOUND, 404, "Resource not found", "not-found"),
    (ErrorCode.METHOD_NOT_ALLOWED, 405, "Method not allowed", "method-not-allowed"),
    (ErrorCode.CONFLICT, 409, "Conflict", "conflict"),
    (ErrorCode.VERSION_CONFLICT, 409, "Version conflict", "version-conflict"),
    (ErrorCode.UPLOAD_REJECTED, 422, "Upload rejected", "upload-rejected"),
    (ErrorCode.IDEMPOTENCY_IN_PROGRESS, 409, "Idempotency key in progress", "idempotency-in-progress"),
    (ErrorCode.IDEMPOTENCY_KEY_REUSED, 409, "Idempotency key reused", "idempotency-key-reused"),
    (ErrorCode.PAYLOAD_TOO_LARGE, 413, "Payload too large", "payload-too-large"),
    (ErrorCode.UNSUPPORTED_MEDIA_TYPE, 415, "Unsupported media type", "unsupported-media-type"),
    (ErrorCode.RATE_LIMITED, 429, "Rate limit exceeded", "rate-limited"),
    (ErrorCode.INTERNAL_ERROR, 500, "Internal server error", "internal-error"),
    (ErrorCode.NOT_IMPLEMENTED, 501, "Not implemented", "not-implemented"),
    (ErrorCode.DEPENDENCY_UNAVAILABLE, 503, "Dependency unavailable", "dependency-unavailable"),
    (ErrorCode.CIRCUIT_OPEN, 503, "Circuit breaker open", "circuit-open"),
    (ErrorCode.SERVICE_DRAINING, 503, "Service is draining", "service-draining"),
    (ErrorCode.TIMEOUT, 504, "Request timed out", "timeout"),
    (ErrorCode.BACKEND_UNAVAILABLE, 503, "Backend unavailable", "backend-unavailable"),
    (ErrorCode.SCHEMA_OUT_OF_DATE, 503, "Database schema out of date", "schema-out-of-date"),
    (ErrorCode.TENANT_REQUIRED, 400, "Tenant required", "tenant-required"),
    (ErrorCode.TENANT_NOT_FOUND, 404, "Tenant not found", "tenant-not-found"),
    (ErrorCode.TENANT_MISMATCH, 403, "Tenant mismatch", "tenant-mismatch"),
    (ErrorCode.TENANT_SUSPENDED, 403, "Tenant suspended", "tenant-suspended"),
    (ErrorCode.TENANT_NOT_READY, 503, "Tenant not ready", "tenant-not-ready"),
    (ErrorCode.TENANT_QUOTA_EXCEEDED, 429, "Tenant quota exceeded", "tenant-quota-exceeded"),
    (ErrorCode.TENANT_CROSS_ACCESS, 404, "Resource not found", "not-found"),
    (ErrorCode.USER_NOT_FOUND, 404, "User not found", "user-not-found"),
    (ErrorCode.USER_EMAIL_TAKEN, 409, "Email already registered", "user-email-taken"),
    (ErrorCode.USER_DISABLED, 403, "User disabled", "user-disabled"),
    (ErrorCode.USER_WEAK_PASSWORD, 422, "Weak password", "user-weak-password"),
    (ErrorCode.USER_CANNOT_DELETE_SELF, 409, "Cannot delete self", "user-cannot-delete-self"),
)

SPECS: Final[dict[ErrorCode, ProblemSpec]] = {
    code: ProblemSpec(status=status, title=title, slug=slug)
    for code, status, title, slug in _SPECS
}

assert set(SPECS) == set(ErrorCode), "每个 ErrorCode 必须注册 ProblemSpec"


def spec_for(code: ErrorCode) -> ProblemSpec:
    return SPECS.get(code, SPECS[ErrorCode.INTERNAL_ERROR])
