"""文档页路由：`/docs`（HTML）+ 指向 `/openapi.json` 的契约入口。"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from swiftapi.config.settings import DocsSettings
from swiftapi.core.docs.ui import render_docs
from swiftapi.core.http.responses import HTMLResponse, Response
from swiftapi.core.http.routing import Router


def build_docs_router(
    settings: DocsSettings, openapi_provider: Callable[[], dict[str, Any]]
) -> Router:
    router = Router(tags=("docs",))

    @router.get(settings.path, include_in_schema=False)
    async def docs_page() -> Response:
        return HTMLResponse(render_docs(openapi_provider(), title=settings.title))

    return router


__all__ = ["build_docs_router"]
