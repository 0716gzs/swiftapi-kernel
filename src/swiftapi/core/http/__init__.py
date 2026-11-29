"""自研 ASGI 微框架（零 Web 框架依赖）。

业务只依赖这五个名字：`App` / `Router` / `Request` / `Response` / `JSONResponse`，
以及参数标记 `Path` / `Query` / `Header` / `Body` / `Depends`。
"""

from __future__ import annotations

from swiftapi.core.http.app import App
from swiftapi.core.http.cors import CORSMiddleware
from swiftapi.core.http.params import Body, Depends, Header, Path, Query
from swiftapi.core.http.request import Request
from swiftapi.core.http.responses import (
    HTMLResponse,
    JSONResponse,
    NoContentResponse,
    PlainTextResponse,
    Response,
    StreamingResponse,
)
from swiftapi.core.http.routing import Route, Router
from swiftapi.core.http.types import ASGIApp, Headers, Message, Receive, Scope, Send

__all__ = [
    "ASGIApp",
    "App",
    "Body",
    "CORSMiddleware",
    "Depends",
    "HTMLResponse",
    "Header",
    "Headers",
    "JSONResponse",
    "Message",
    "NoContentResponse",
    "Path",
    "PlainTextResponse",
    "Query",
    "Receive",
    "Request",
    "Response",
    "Route",
    "Router",
    "Scope",
    "Send",
    "StreamingResponse",
]
