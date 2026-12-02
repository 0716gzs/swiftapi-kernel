"""后台管理不进 /docs：`/admin` 的页面与接口只挂路由，不进 OpenAPI。"""

from __future__ import annotations

from pathlib import Path

from swiftapi.app.factory import build_app
from swiftapi.config.settings import Settings


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        app={"env": "test"},
        docs={"enabled": True},
        admin={"enabled": True},
        database={"url": f"sqlite+aiosqlite:///{tmp_path}/docs.db"},
    )


def test_admin_paths_absent_from_openapi(tmp_path: Path) -> None:
    app = build_app(_settings(tmp_path))

    paths = app.openapi()["paths"]

    assert not [path for path in paths if path.startswith("/admin")], sorted(paths)


def test_admin_routes_are_still_mounted(tmp_path: Path) -> None:
    """不进文档 ≠ 不挂载：后台页面必须照常可访问。"""
    app = build_app(_settings(tmp_path))

    assert any(route.path.startswith("/admin") for route in app.router.routes)
    assert all(
        not route.include_in_schema
        for route in app.router.routes
        if route.path.startswith("/admin")
    )
