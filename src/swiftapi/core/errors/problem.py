"""RFC 9457 Problem Details 模型。

对外契约：所有错误响应都是 `application/problem+json`，且结构一致。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from swiftapi.core.errors.codes import ErrorCode, spec_for


class FieldError(BaseModel):
    """字段级校验错误：loc 是路径，msg 是给人看的，type 是给程序看的。"""

    model_config = ConfigDict(frozen=True)

    loc: list[str | int]
    msg: str
    type: str


class ProblemDetail(BaseModel):
    model_config = ConfigDict(frozen=True)

    type: str = Field(description="问题类型的文档 URI")
    title: str = Field(description="稳定的短标题，不随实例变化")
    status: int
    code: str = Field(description="错误码，来自 ErrorCode 枚举")
    detail: str = Field(description="本实例的具体说明")
    instance: str | None = Field(default=None, description="请求路径")
    trace_id: str | None = None
    errors: list[FieldError] | None = Field(default=None, description="仅 422 出现")


def build_problem(
    code: ErrorCode,
    *,
    detail: str | None = None,
    instance: str | None = None,
    trace_id: str | None = None,
    errors: list[FieldError] | None = None,
    status: int | None = None,
) -> dict[str, Any]:
    spec = spec_for(code)
    payload = ProblemDetail(
        type=spec.type_uri,
        title=spec.title,
        status=status or spec.status,
        code=str(code),
        detail=detail or spec.title,
        instance=instance,
        trace_id=trace_id,
        errors=errors,
    )
    return payload.model_dump(exclude_none=True)
