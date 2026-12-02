"""分页：复用内核契约，项目内统一从这里 import。

    from __PROJECT__.common.pagination import Page, PageParams, to_page
"""

from __future__ import annotations

from swiftapi.core.http.pagination import Page, PageParams, to_page

__all__ = ["Page", "PageParams", "to_page"]
