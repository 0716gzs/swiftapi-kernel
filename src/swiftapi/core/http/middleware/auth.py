"""认证中间件：Bearer JWT → Principal + tenant claim。

未带令牌不报错（由路由的权限依赖决定是否 401）；
带了但无效 → 直接 401，避免"坏令牌被当作匿名"。
"""

from __future__ import annotations

from swiftapi.core.errors.base import AppError
from swiftapi.core.errors.codes import ErrorCode
from swiftapi.core.errors.handlers import problem_response
from swiftapi.core.http.request import Request
from swiftapi.core.http.types import ASGIApp, Receive, Scope, Send
from swiftapi.core.security.jwt import JwtVerifier
from swiftapi.core.security.principal import Principal


class AuthMiddleware:
    def __init__(self, app: ASGIApp, *, verifier: JwtVerifier) -> None:
        self.app = app
        self.verifier = verifier

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope, receive)
        authorization = request.headers.get("authorization") or ""
        if not authorization.lower().startswith("bearer "):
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
