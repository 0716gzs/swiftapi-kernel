"""租户中间件：解析 → 绑定 contextvar → 响应后清理。"""

from __future__ import annotations

from swiftapi.config.settings import Settings
from swiftapi.core.errors.codes import ErrorCode
from swiftapi.core.errors.handlers import problem_response
from swiftapi.core.http.request import Request
from swiftapi.core.http.types import ASGIApp, Receive, Scope, Send
from swiftapi.core.tenant.context import bind_tenant, reset_tenant
from swiftapi.core.tenant.resolver import TenantResolverService


class TenantMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        *,
        settings: Settings,
        resolver: TenantResolverService,
    ) -> None:
        self.app = app
        self.settings = settings
        self.resolver = resolver

    def _public_paths(self) -> frozenset[str]:
        return frozenset(
            {
                "/livez",
                "/readyz",
                "/metrics",
                "/openapi.json",
                self.settings.docs.path,
            }
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not self.settings.tenant.enabled:
            await self.app(scope, receive, send)
            return

        request = Request(scope, receive)
        context = self.resolver.resolve(request)
        if context is None:
            # 公开端点（探针/契约/文档）不要求租户
            if request.path in self._public_paths():
                await self.app(scope, receive, send)
                return
            # 未认证请求交给权限依赖决定（401 优先于 400）
            if request.state.get("principal") is None:
                await self.app(scope, receive, send)
                return
            if self.settings.tenant.require_resolved:
                response = problem_response(
                    ErrorCode.TENANT_REQUIRED,
                    detail=f"缺少租户标识（{self.settings.tenant.header_name} 或路径前缀）",
                    instance=request.path,
                )
                await response(scope, receive, send)
                return
            await self.app(scope, receive, send)
            return

        principal = request.state.get("principal")
        if principal is not None:
            allowed: frozenset[str] = getattr(principal, "tenants", frozenset())
            claim = request.state.get("tenant_claim")
            if claim and claim != context.slug:
                response = problem_response(
                    ErrorCode.TENANT_MISMATCH,
                    detail="令牌租户与请求租户不一致",
                    instance=request.path,
                )
                await response(scope, receive, send)
                return
            if allowed and context.slug not in allowed:
                response = problem_response(
                    ErrorCode.TENANT_MISMATCH,
                    detail="无权访问该租户",
                    instance=request.path,
                )
                await response(scope, receive, send)
                return

        request.state["tenant"] = context
        token = bind_tenant(context)
        try:
            await self.app(scope, receive, send)
        finally:
            reset_tenant(token)


__all__ = ["TenantMiddleware"]
