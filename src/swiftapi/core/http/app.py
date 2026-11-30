"""ASGI 应用：装配、中间件链、异常分发、请求作用域、超时、优雅停机。

调用链（与架构文档 §9.2 一致）：
    ASGI server → 用户中间件（后加者在外层）→ 路由匹配 → 参数绑定 → handler → 响应
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from types import SimpleNamespace
from typing import Any

from pydantic import BaseModel

from swiftapi.core.container import Container, ContainerError, RequestScope
from swiftapi.core.errors.codes import ErrorCode
from swiftapi.core.errors.handlers import problem_response
from swiftapi.core.http.openapi import build_openapi
from swiftapi.core.http.params import resolve
from swiftapi.core.http.request import Request
from swiftapi.core.http.responses import JSONResponse, Response
from swiftapi.core.http.routing import Handler, Route, Router
from swiftapi.core.http.types import ASGIApp, Message, Receive, Scope, Send

ErrorHandler = Callable[[Request, BaseException], Awaitable[Response]]
Lifespan = Callable[["App"], AbstractAsyncContextManager[None]]


class App:
    def __init__(
        self,
        *,
        title: str = "SwiftAPI",
        version: str = "0.0.0",
        description: str = "",
        openapi_url: str = "/openapi.json",
        lifespan: Lifespan | None = None,
        container: Container | None = None,
        request_timeout_s: float = 5.0,
        graceful_shutdown_timeout_s: float = 25.0,
    ) -> None:
        self.title = title
        self.version = version
        self.description = description
        self.openapi_url = openapi_url
        # 不内置 UI：文档页由 docs_ui 接管（P4），契约本身始终可用
        self.docs_url: str | None = None
        self.redoc_url: str | None = None
        self.debug = False
        self.state = SimpleNamespace(ready=False)
        self.container = container
        self.request_timeout_s = request_timeout_s
        self.graceful_shutdown_timeout_s = graceful_shutdown_timeout_s
        self.router = Router()
        self.user_middleware: list[tuple[type[Any], dict[str, Any]]] = []
        self.exception_handlers: dict[type[BaseException], ErrorHandler] = {}
        self._lifespan = lifespan
        self._lifespan_cm: AbstractAsyncContextManager[None] | None = None
        self._stack: ASGIApp | None = None
        self._active = 0
        self._draining = False
        self._idle = asyncio.Event()
        self._idle.set()
        if openapi_url:
            self.router.add_route(openapi_url, self._openapi_endpoint, include_in_schema=False)

        # 默认错误契约：裸 App 也返回 problem+json（否则 404/422 会变成 500）
        from swiftapi.core.errors.handlers import register_exception_handlers

        register_exception_handlers(self)

    # ---------------- 装配 ----------------

    def add_middleware(self, middleware_class: type[Any], **options: Any) -> None:
        if self._stack is not None:
            raise RuntimeError("中间件必须在首次请求之前注册")
        self.user_middleware.append((middleware_class, options))

    def add_exception_handler(
        self, exc_type: type[BaseException], handler: ErrorHandler
    ) -> None:
        self.exception_handlers[exc_type] = handler

    def include_router(self, router: Router, *, prefix: str = "") -> None:
        self.router.include_router(router, prefix=prefix)

    def get(self, path: str, **kwargs: Any) -> Callable[[Handler], Handler]:
        return self.router.get(path, **kwargs)

    def post(self, path: str, **kwargs: Any) -> Callable[[Handler], Handler]:
        return self.router.post(path, **kwargs)

    def put(self, path: str, **kwargs: Any) -> Callable[[Handler], Handler]:
        return self.router.put(path, **kwargs)

    def patch(self, path: str, **kwargs: Any) -> Callable[[Handler], Handler]:
        return self.router.patch(path, **kwargs)

    def delete(self, path: str, **kwargs: Any) -> Callable[[Handler], Handler]:
        return self.router.delete(path, **kwargs)

    def openapi(self) -> dict[str, Any]:
        return build_openapi(self)

    @property
    def lifespan_context(self) -> AbstractAsyncContextManager[None] | None:
        return self._lifespan(self) if self._lifespan else None

    # ---------------- 优雅停机 ----------------

    @property
    def active_requests(self) -> int:
        return self._active

    def begin_drain(self) -> None:
        """停止接收新请求：新请求直接 503 SERVICE_DRAINING。"""
        self._draining = True

    async def wait_idle(self, timeout_s: float) -> bool:
        """等待在飞请求结束；返回是否在超时前清空。"""
        if self._active == 0:
            return True
        try:
            async with asyncio.timeout(timeout_s):
                await self._idle.wait()
        except TimeoutError:
            return False
        return True

    # ---------------- ASGI ----------------

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self._handle_lifespan(receive, send)
            return
        if self._stack is None:
            self._stack = self._build_stack()
        await self._stack(scope, receive, send)

    def _build_stack(self) -> ASGIApp:
        app: ASGIApp = self._handle_http
        for middleware_class, options in self.user_middleware:
            app = middleware_class(app, **options)
        return app

    async def _handle_lifespan(self, receive: Receive, send: Send) -> None:
        while True:
            message: Message = await receive()
            if message["type"] == "lifespan.startup":
                try:
                    if self._lifespan is not None:
                        self._lifespan_cm = self._lifespan(self)
                        await self._lifespan_cm.__aenter__()
                    self.state.ready = True
                except BaseException as exc:  # 启动失败必须让服务器知道
                    await send({"type": "lifespan.startup.failed", "message": str(exc)})
                else:
                    await send({"type": "lifespan.startup.complete"})
            elif message["type"] == "lifespan.shutdown":
                try:
                    if self._lifespan_cm is not None:
                        await self._lifespan_cm.__aexit__(None, None, None)
                        self._lifespan_cm = None
                    self.state.ready = False
                except BaseException as exc:
                    await send({"type": "lifespan.shutdown.failed", "message": str(exc)})
                else:
                    await send({"type": "lifespan.shutdown.complete"})
                return

    async def _handle_http(self, scope: Scope, receive: Receive, send: Send) -> None:
        request = Request(scope, receive)

        if self._draining:
            response: Response = problem_response(
                ErrorCode.SERVICE_DRAINING,
                detail="实例正在停机，请重试其他实例",
                instance=request.path,
                headers={"Connection": "close"},
            )
            await response(scope, receive, send)
            return

        self._active += 1
        self._idle.clear()
        request_scope = RequestScope()
        try:
            route, path_params = self.router.resolve(request.method, request.path)
            scope["route"] = route
            request.path_params = path_params
            kwargs = await resolve(
                route.plan,
                request,
                container=self.container,
                request_scope=request_scope,
            )
            result = await self._invoke(route, kwargs)
            response = self._to_response(result, route)
        except TimeoutError:
            response = problem_response(
                ErrorCode.TIMEOUT,
                detail=f"请求超过 {self.request_timeout_s:.1f}s 预算",
                instance=request.path,
            )
        except Exception as exc:
            response = await self._dispatch_error(exc, request)
        finally:
            self._active -= 1
            if self._active == 0:
                self._idle.set()
            await request_scope.close()

        if request.method == "HEAD":
            response = Response(b"", status_code=response.status_code, headers=response.headers)
        await response(scope, receive, send)

    async def _invoke(self, route: Route, kwargs: dict[str, Any]) -> Any:
        if self.request_timeout_s <= 0:
            return await route.handler(**kwargs)
        async with asyncio.timeout(self.request_timeout_s):
            return await route.handler(**kwargs)

    def _to_response(self, result: Any, route: Route) -> Response:
        if isinstance(result, Response):
            return result
        if route.response_model is not None:
            validated = route.response_model.model_validate(result)
            payload: Any = validated.model_dump(mode="json")
        elif isinstance(result, BaseModel):
            payload = result.model_dump(mode="json")
        else:
            payload = result
        return JSONResponse(payload, status_code=route.status_code)

    async def _dispatch_error(self, exc: BaseException, request: Request) -> Response:
        """唯一分发入口：只认注册过的处理器，未注册直接抛（由服务器记录）。"""
        for exc_type, handler in self.exception_handlers.items():
            if isinstance(exc, exc_type):
                return await handler(request, exc)
        if isinstance(exc, ContainerError):
            raise exc
        raise exc

    async def _openapi_endpoint(self, request: Request) -> Response:
        return JSONResponse(self.openapi())
