"""请求级上下文：request_id / trace_id / 租户 / 用户。

用不可变 dataclass + 单个 ContextVar，避免多个 ContextVar 之间不一致。
"""

from __future__ import annotations

import re
import uuid
from contextvars import ContextVar, Token
from dataclasses import dataclass, replace

_TRACEPARENT_RE = re.compile(r"^00-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}$")


@dataclass(frozen=True, slots=True)
class RequestContext:
    request_id: str
    trace_id: str
    span_id: str
    tenant_id: str | None = None
    user_id: str | None = None


_ctx: ContextVar[RequestContext | None] = ContextVar("swiftapi_request_context", default=None)


def new_request_id() -> str:
    return uuid.uuid4().hex


def new_trace_id() -> str:
    return uuid.uuid4().hex


def new_span_id() -> str:
    return uuid.uuid4().hex[:16]


def parse_traceparent(value: str | None) -> tuple[str, str] | None:
    """解析 W3C traceparent，非法则返回 None（不抛错，避免坏 header 打挂请求）。"""
    if not value:
        return None
    match = _TRACEPARENT_RE.match(value.strip().lower())
    if not match:
        return None
    trace_id, parent_span = match.group(1), match.group(2)
    if trace_id == "0" * 32 or parent_span == "0" * 16:
        return None
    return trace_id, parent_span


def bind(
    *,
    request_id: str | None = None,
    traceparent: str | None = None,
) -> Token[RequestContext | None]:
    """绑定请求上下文；已有 trace 时沿用上游 trace_id（链路串联）。"""
    parsed = parse_traceparent(traceparent)
    ctx = RequestContext(
        request_id=request_id or new_request_id(),
        trace_id=parsed[0] if parsed else new_trace_id(),
        span_id=new_span_id(),
    )
    return _ctx.set(ctx)


def unbind(token: Token[RequestContext | None]) -> None:
    _ctx.reset(token)


def current() -> RequestContext | None:
    return _ctx.get()


def trace_id() -> str | None:
    ctx = _ctx.get()
    return ctx.trace_id if ctx else None


def request_id() -> str | None:
    ctx = _ctx.get()
    return ctx.request_id if ctx else None


def tenant_id() -> str | None:
    ctx = _ctx.get()
    return ctx.tenant_id if ctx else None


def with_tenant(value: str | None) -> Token[RequestContext | None] | None:
    ctx = _ctx.get()
    if ctx is None:
        return None
    return _ctx.set(replace(ctx, tenant_id=value))


def with_user(value: str | None) -> Token[RequestContext | None] | None:
    ctx = _ctx.get()
    if ctx is None:
        return None
    return _ctx.set(replace(ctx, user_id=value))
