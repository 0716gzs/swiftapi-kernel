"""脚手架：startproject / startapp + 三级路由。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap


def _run(args: list[str], cwd=None, env=None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "swiftapi.cli.main", *args],
        capture_output=True,
        text=True,
        cwd=cwd,
        env=env,
        check=False,
    )


def _probe(project_root, code: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=project_root,
        env={**os.environ, "PYTHONPATH": str(project_root)},
        capture_output=True,
        text=True,
        check=False,
    )


def test_startproject_creates_apps_layout(tmp_path) -> None:
    result = _run(["startproject", "demo", "--dir", str(tmp_path)])
    assert result.returncode == 0, result.stderr

    root = tmp_path / "demo"
    for expected in (
        "main.py",
        "models.py",
        "core/settings.py",
        "database/db.py",
        "common/pagination.py",
        "middleware/access_log.py",
        "utils/security.py",
        "log/.gitkeep",
        "tests/__init__.py",
        "apps/__init__.py",
        "apps/router.py",
        "apps/admin/router.py",
        "apps/admin/api/user.py",
        "apps/admin/crud/crud_user.py",
        "apps/admin/model/user.py",
        "apps/admin/schema/user.py",
        "apps/admin/service/user_service.py",
        ".env.example",
    ):
        assert (root / expected).exists(), expected

    settings_text = (root / "core" / "settings.py").read_text()
    assert "__PROJECT__" not in settings_text
    assert '"name": "demo"' in settings_text

    probe = _probe(
        tmp_path,
        "import demo.main as m; app=m.create_app();"
        "print(sorted(p for p in app.openapi()['paths']))",
    )
    assert probe.returncode == 0, probe.stderr
    # 后台管理不进 /docs：只有 /version 这类内核路由
    assert "/api/v1/admin" not in probe.stdout
    assert "/version" in probe.stdout


def test_app_reference_prefers_project(tmp_path, monkeypatch) -> None:
    assert _run(["startproject", "demo", "--dir", str(tmp_path)]).returncode == 0
    monkeypatch.chdir(tmp_path / "demo")
    from swiftapi.cli.appref import discover_app_reference

    try:
        assert discover_app_reference() == "demo.main:create_app"
        assert discover_app_reference("custom.factory:make") == "custom.factory:make"
    finally:
        # 进程内 import 会缓存 demo 包，污染后续用同名包的其他测试
        for name in [key for key in sys.modules if key == "demo" or key.startswith("demo.")]:
            del sys.modules[name]


def test_openapi_export_uses_project_app(tmp_path) -> None:
    """导出契约必须是项目应用（含业务路由），不是内核默认应用。"""
    assert _run(["startproject", "demo", "--dir", str(tmp_path)]).returncode == 0
    assert _run(["startapp", "orders"], cwd=tmp_path / "demo").returncode == 0
    out = tmp_path / "spec.json"
    result = _run(["openapi", "spec", "--out", str(out)], cwd=tmp_path / "demo")
    assert result.returncode == 0, result.stdout + result.stderr
    paths = json.loads(out.read_text(encoding="utf-8"))["paths"]
    assert "/api/v1/orders/ping" in paths
    assert not [path for path in paths if path.startswith("/api/v1/admin")]
    assert "/version" in paths


def test_cli_explicit_settings_from_project_root(tmp_path) -> None:
    """`-s demo.core.settings` 在项目根目录必须可用（脚手架 README 的写法）。"""
    assert _run(["startproject", "demo", "--dir", str(tmp_path)]).returncode == 0
    result = _run(["config", "show", "-s", "demo.core.settings"], cwd=tmp_path / "demo")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "demo" in result.stdout


def test_main_script_runs_from_project_root(tmp_path) -> None:
    """README 让用户 `cd 项目 && python main.py --reload`，必须能导入项目包。"""
    assert _run(["startproject", "demo", "--dir", str(tmp_path)]).returncode == 0
    probe = subprocess.run(
        [sys.executable, "main.py", "--help"],
        cwd=tmp_path / "demo",
        capture_output=True,
        text=True,
        check=False,
    )
    assert probe.returncode == 0, probe.stderr
    assert "--reload" in probe.stdout


def test_startapp_registers_route_automatically(tmp_path) -> None:
    assert _run(["startproject", "demo", "--dir", str(tmp_path)]).returncode == 0
    created = _run(["startapp", "orders"], cwd=tmp_path / "demo")
    assert created.returncode == 0, created.stderr

    app_root = tmp_path / "demo" / "apps" / "orders"
    for layer in ("api", "crud", "model", "schema", "service"):
        assert (app_root / layer / "__init__.py").exists(), layer

    # 初始模板：一条能跑的 CRUD 竖切（orders → order）
    for expected in (
        "api/order.py",
        "api/health.py",
        "crud/crud_order.py",
        "model/order.py",
        "schema/order.py",
        "service/order_service.py",
        "router.py",
        "README.md",
    ):
        assert (app_root / expected).exists(), expected
    assert "class Order(" in (app_root / "model" / "order.py").read_text()
    assert "from demo.apps.orders.model.order import Order" in (
        tmp_path / "demo" / "models.py"
    ).read_text()

    probe = _probe(
        tmp_path,
        "import demo.main as m;"
        "app=m.create_app();"
        "print([p for p in app.openapi()['paths'] if 'api/v1' in p])",
    )
    assert probe.returncode == 0, probe.stderr
    assert "/api/v1/orders" in probe.stdout
    assert "/api/v1/orders/{row_id}" in probe.stdout
    assert "/api/v1/orders/ping" in probe.stdout


def test_startapp_creates_apps_dir_when_missing(tmp_path) -> None:
    """没有 apps/ 的项目：先建 apps/（含 __init__ 与 router），再建应用。"""
    root = tmp_path / "bare"
    (root / "core").mkdir(parents=True)
    (root / "__init__.py").write_text("", encoding="utf-8")
    (root / "core" / "__init__.py").write_text("", encoding="utf-8")
    (root / "core" / "settings.py").write_text(
        'settings = {"app": {"name": "bare", "env": "dev"}}', encoding="utf-8"
    )

    result = _run(["startapp", "shop"], cwd=root)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (root / "apps" / "__init__.py").exists()
    assert (root / "apps" / "router.py").exists()
    assert (root / "apps" / "shop" / "api" / "health.py").exists()
    assert (root / "apps" / "shop" / "model" / "shop.py").exists()


def test_startapp_requires_project_root(tmp_path) -> None:
    result = _run(["startapp", "orders"], cwd=tmp_path)
    assert result.returncode == 1
    assert "找不到项目根" in result.stdout + result.stderr


def test_startapp_refuses_duplicate(tmp_path) -> None:
    assert _run(["startproject", "demo", "--dir", str(tmp_path)]).returncode == 0
    assert _run(["startapp", "orders"], cwd=tmp_path / "demo").returncode == 0
    again = _run(["startapp", "orders"], cwd=tmp_path / "demo")
    assert again.returncode == 1
    assert "已存在" in again.stdout + again.stderr


def test_live_server_serves_app_ping(tmp_path) -> None:
    """真实 ASGI 调用：确认蓝图三级路由在运行期生效。"""
    assert _run(["startproject", "demo", "--dir", str(tmp_path)]).returncode == 0
    assert _run(["startapp", "orders"], cwd=tmp_path / "demo").returncode == 0

    code = (
        "import asyncio, httpx, demo.main as m\n"
        "app = m.create_app()\n"
        "async def main():\n"
        "    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),"
        " base_url='http://t') as c:\n"
        "        r = await c.get('/api/v1/orders/ping')\n"
        "        print(r.status_code, r.json())\n"
        "asyncio.run(main())\n"
    )
    probe = _probe(tmp_path, code)
    assert probe.returncode == 0, probe.stderr
    assert "200" in probe.stdout and "orders" in probe.stdout


def test_models_entrypoint_feeds_migration(tmp_path) -> None:
    """models.py 是迁移入口：导入模型才能建表。"""
    project = tmp_path / "demo"
    assert _run(["startproject", "demo", "--dir", str(tmp_path)]).returncode == 0
    assert _run(["startapp", "orders"], cwd=project).returncode == 0

    (project / "apps" / "orders" / "model" / "order.py").write_text(
        textwrap.dedent(
            """
            import uuid
            from uuid import UUID

            from sqlalchemy.orm import Mapped, mapped_column

            from swiftapi.db import BaseModel, ShortText, UUIDType


            class Order(BaseModel):
                __tablename__ = "order_demo"
                __module_schema__ = "orders"

                id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid.uuid4)
                code: Mapped[str] = mapped_column(ShortText(16))
            """
        ),
        encoding="utf-8",
    )
    with (project / "models.py").open("a", encoding="utf-8") as handle:
        handle.write("\nfrom demo.apps.orders.model.order import Order  # noqa: F401\n")

    result = _run(
        ["db", "revision", "--models", "demo.models", "-m", "init", "--dir", "migrations"],
        cwd=project,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    migration = next((project / "migrations").glob("*.py")).read_text()
    assert "order_demo" in migration
