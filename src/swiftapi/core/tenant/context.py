"""租户上下文：请求级不可变对象（架构文档 §17.4）。"""

from __future__ import annotations

from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from uuid import UUID

from swiftapi.config.settings import TenantStrategy
from swiftapi.core.errors.base import TenantRequired


@dataclass(frozen=True, slots=True)
class TenantContext:
    id: UUID
    slug: str
    strategy: TenantStrategy = TenantStrategy.ROW
    # schema 级：PostgreSQL schema 名（未加引号）
    schema: str | None = None
    # database 级：该租户独立库的连接串（含密码，禁止 repr/日志）
    database_url: str | None = field(default=None, repr=False)

    @property
    def is_row(self) -> bool:
        return self.strategy is TenantStrategy.ROW

    @property
    def is_schema(self) -> bool:
        return self.strategy is TenantStrategy.SCHEMA

    @property
    def is_database(self) -> bool:
        return self.strategy is TenantStrategy.DATABASE


_ctx: ContextVar[TenantContext | None] = ContextVar("swiftapi_tenant", default=None)


def bind_tenant(context: TenantContext) -> Token[TenantContext | None]:
    return _ctx.set(context)


def reset_tenant(token: Token[TenantContext | None]) -> None:
    _ctx.reset(token)


def current_tenant() -> TenantContext | None:
    return _ctx.get()


def current_tenant_id() -> UUID:
    """请求上下文里的租户；未开启多租户时回落到默认租户（不再让业务写 fallback）。"""
    context = _ctx.get()
    if context is not None:
        return context.id
    from swiftapi.config.constants import DEFAULT_TENANT_ID

    return DEFAULT_TENANT_ID


def require_tenant() -> TenantContext:
    context = _ctx.get()
    if context is None:
        raise TenantRequired("当前请求没有绑定租户")
    return context


__all__ = [
    "TenantContext",
    "bind_tenant",
    "current_tenant",
    "current_tenant_id",
    "require_tenant",
    "reset_tenant",
]
