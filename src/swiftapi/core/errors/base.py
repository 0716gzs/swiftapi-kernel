"""异常体系：领域错误与 HTTP 解耦。

规则（架构文档 §9.4）：
- service 抛 `AppError` 子类或 `DomainError`，**禁止**抛 `HTTPException`；
- 只有到 handlers 层才翻译成 HTTP 状态码；
- `expose=False` 时对外只给固定文案，真实信息只进日志。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, ClassVar

from swiftapi.core.errors.codes import ErrorCode, spec_for


class AppError(Exception):
    """所有可预期错误的基类。"""

    default_code: ClassVar[ErrorCode] = ErrorCode.INTERNAL_ERROR
    default_expose: ClassVar[bool] = True

    def __init__(
        self,
        detail: str | None = None,
        *,
        code: ErrorCode | None = None,
        headers: Mapping[str, str] | None = None,
        extra: Mapping[str, Any] | None = None,
        expose: bool | None = None,
    ) -> None:
        self.code: ErrorCode = code or self.default_code
        self.detail: str = detail or spec_for(self.code).title
        self.headers: dict[str, str] = dict(headers or {})
        self.extra: dict[str, Any] = dict(extra or {})
        self.expose: bool = self.default_expose if expose is None else expose
        super().__init__(self.detail)

    @property
    def status(self) -> int:
        return spec_for(self.code).status

    @property
    def title(self) -> str:
        return spec_for(self.code).title

    def __str__(self) -> str:
        return f"[{self.code}] {self.detail}"


class DomainError(AppError):
    """业务模块自定义错误：必须显式给出 code。"""

    def __init__(self, code: ErrorCode, detail: str | None = None, **kwargs: Any) -> None:
        super().__init__(detail, code=code, **kwargs)


class NotFound(AppError):
    default_code = ErrorCode.NOT_FOUND


class MethodNotAllowed(AppError):
    default_code = ErrorCode.METHOD_NOT_ALLOWED

    def __init__(self, allowed: list[str] | None = None, detail: str | None = None) -> None:
        headers = {"Allow": ", ".join(allowed or [])} if allowed else None
        super().__init__(detail, headers=headers)


class Conflict(AppError):
    default_code = ErrorCode.CONFLICT


class VersionConflict(AppError):
    default_code = ErrorCode.VERSION_CONFLICT


class PermissionDenied(AppError):
    default_code = ErrorCode.PERMISSION_DENIED


class Unauthenticated(AppError):
    default_code = ErrorCode.UNAUTHENTICATED


class TokenExpired(AppError):
    default_code = ErrorCode.TOKEN_EXPIRED


class PayloadTooLarge(AppError):
    default_code = ErrorCode.PAYLOAD_TOO_LARGE


class UnsupportedMediaType(AppError):
    default_code = ErrorCode.UNSUPPORTED_MEDIA_TYPE


class RateLimited(AppError):
    default_code = ErrorCode.RATE_LIMITED

    def __init__(self, detail: str | None = None, *, retry_after: int = 1, **kwargs: Any) -> None:
        headers = dict(kwargs.pop("headers", {}) or {})
        headers.setdefault("Retry-After", str(max(1, retry_after)))
        super().__init__(detail, headers=headers, **kwargs)


class DependencyUnavailable(AppError):
    default_code = ErrorCode.DEPENDENCY_UNAVAILABLE


class CircuitOpen(AppError):
    default_code = ErrorCode.CIRCUIT_OPEN


class ServiceDraining(AppError):
    default_code = ErrorCode.SERVICE_DRAINING

    def __init__(self, detail: str | None = None, **kwargs: Any) -> None:
        headers = dict(kwargs.pop("headers", {}) or {})
        headers.setdefault("Connection", "close")
        super().__init__(detail, headers=headers, **kwargs)


class RequestTimeout(AppError):
    default_code = ErrorCode.TIMEOUT


class UploadRejected(AppError):
    """扫描钩子判定文件不合格（病毒/敏感内容）。"""

    default_code = ErrorCode.UPLOAD_REJECTED


class InvalidArgument(AppError):
    """客户端参数不合法（如排序字段不存在）——422，不是 500。"""

    default_code = ErrorCode.VALIDATION_ERROR


class FeatureNotImplemented(AppError):
    """显式占位：接口已注册但业务未实现（501，而不是假装 200）。"""

    default_code = ErrorCode.NOT_IMPLEMENTED


class InternalError(AppError):
    default_code = ErrorCode.INTERNAL_ERROR
    default_expose = False


class TenantError(AppError):
    """多租户错误族的基类，子类指定具体 code。"""


class TenantNotFound(TenantError):
    default_code = ErrorCode.TENANT_NOT_FOUND


class TenantMismatch(TenantError):
    default_code = ErrorCode.TENANT_MISMATCH


class TenantSuspended(TenantError):
    default_code = ErrorCode.TENANT_SUSPENDED


class TenantRequired(TenantError):
    default_code = ErrorCode.TENANT_REQUIRED
