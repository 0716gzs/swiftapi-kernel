"""请求校验异常：参数绑定失败时抛出，由 App 统一转成 422 problem+json。"""

from __future__ import annotations

from swiftapi.core.errors.problem import FieldError


class RequestValidationError(Exception):
    def __init__(self, errors: list[FieldError]) -> None:
        self.errors = errors
        super().__init__(f"{len(errors)} validation error(s)")
