"""认证中间件：Bearer JWT / 后台会话 Cookie → Principal + tenant claim。

顺序与安全边界：
- 带了 Bearer 但无效 → 直接 401，避免"坏令牌被当作匿名"；
- 没带 Bearer 且路径在后台前缀下 → 尝试后台 Cookie；Cookie 无效不在这里报错，
  由后台路由决定是跳登录页还是 401（登录页本身必须可访问）；
- 后台 Cookie 只对 `admin.path` 生效，不污染业务 API。
"""

from __future__ import annotations

from swiftapi.core.admin.session import COOKIE_NAME, AdminSessionCodec
from swiftapi.core.errors.base import AppError
from swiftapi.core.errors.codes import ErrorCode
from swiftapi.core.errors.handlers import problem_response
from swiftapi.core.http.request import Request
from swiftapi.core.http.types import ASGIApp, Receive, Scope, Send
from swiftapi.core.security.jwt import JwtVerifier
from swiftapi.core.security.principal import Principal


class AuthMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        *,
        verifier: JwtVerifier | None,
        admin_codec: AdminSessionCodec | None = None,
        admin_path: str = "",
    ) -> None:
        self.app = app
        self.verifier = verifier
        self.admin_codec = admin_codec
        self.admin_path = admin_path.rstrip("/")

    def _is_admin_path(self, path: str) -> bool:
        if not self.admin_path:
            return False
        return path == self.admin_path or path.startswith(f"{self.admin_path}/")

    def _admin_claims(self, request: Request) -> None:
        if self.admin_codec is None:
            return
        token = request.cookies.get(COOKIE_NAME)
        if not token:
            return
        claims = self.admin_codec.verify(token)
        if claims is None:
            return
        request.state["admin_claims"] = claims
        request.state["principal"] = Principal(
            subject=claims.user_id,
            roles=frozenset({claims.role}),
            tenants=frozenset({claims.tenant_slug}) if claims.tenant_slug else frozenset(),
        )
        if claims.tenant_slug:
            request.state["tenant_claim"] = claims.tenant_slug

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope, receive)
        authorization = request.headers.get("authorization") or ""
        if not authorization.lower().startswith("bearer "):
            if self._is_admin_path(request.path):
                self._admin_claims(request)
            await self.app(scope, receive, send)
            return

        if self.verifier is None:  # 未配置 JWT：只支持后台会话
            await self.app(scope, receive, send)
            return

        token = authorization[7:].strip()
        try:
            claims = self.verifier.verify(token)
        except AppError as exc:
            response = problem_response(
                exc.code,
                detail=exc.detail,
                instance=request.path,
                status=exc.status,
            )
            await response(scope, receive, send)
            return
        except Exception:  # 兜底：任何校验异常都按未认证处理
            response = problem_response(
                ErrorCode.UNAUTHENTICATED, detail="令牌无效", instance=request.path
            )
            await response(scope, receive, send)
            return

        request.state["principal"] = Principal(
            subject=claims.subject,
            roles=claims.roles,
            tenants=claims.tenant_slugs,
        )
        if claims.tenant_slug:
            request.state["tenant_claim"] = claims.tenant_slug
        await self.app(scope, receive, send)


__all__ = ["AuthMiddleware"]
