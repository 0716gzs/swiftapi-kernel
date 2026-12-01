"""Django 风格脚手架：startproject / startapp + 三级路由。"""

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


def test_startproject_creates_django_layout(tmp_path) -> None:
    result = _run(["startproject", "demo", "--dir", str(tmp_path)])
    assert result.returncode == 0, result.stderr

    root = tmp_path / "demo"
    for expected in (
        "app.py",
        "router.py",
        "start.py",
        "conf/settings.py",
        "apps/__init__.py",
        "common/__init__.py",
        "logs/.gitkeep",
        "script/start.sh",
        "nginx/nginx.conf",
        ".env.example",
    ):
        assert (root / expected).exists(), expected

    assert (root / "script" / "start.sh").stat().st_mode & 0o111, "start.sh 必须可执行"

    settings_text = (root / "conf" / "settings.py").read_text()
    assert '__PROJECT__' not in settings_text
    assert '"name": "demo"' in settings_text

    probe = _probe(
        tmp_path,
        "import demo.app as m; app=m.create_app();"
        "print(sorted(p for p in app.openapi()['paths']))",
    )
    assert probe.returncode == 0, probe.stderr
    assert "['/version']" in probe.stdout


def test_app_reference_prefers_project(tmp_path, monkeypatch) -> None:
    assert _run(["startproject", "demo", "--dir", str(tmp_path)]).returncode == 0
    monkeypatch.chdir(tmp_path / "demo")
    from swiftapi.cli.appref import discover_app_reference

    try:
        assert discover_app_reference() == "demo.app:create_app"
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
    assert "/version" in paths


def test_cli_explicit_settings_from_project_root(tmp_path) -> None:
    """`-s demo.conf.settings` 在项目根目录必须可用（脚手架 README 的写法）。"""
    assert _run(["startproject", "demo", "--dir", str(tmp_path)]).returncode == 0
    result = _run(["config", "show", "-s", "demo.conf.settings"], cwd=tmp_path / "demo")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "demo" in result.stdout


def test_start_script_runs_from_project_root(tmp_path) -> None:
    """README 让用户 `cd 项目 && python start.py`，必须能导入项目包。"""
    assert _run(["startproject", "demo", "--dir", str(tmp_path)]).returncode == 0
    probe = subprocess.run(
        [sys.executable, "start.py", "--help"],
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

    probe = _probe(
        tmp_path,
        "import asyncio, httpx, demo.app as m;"
        "app=m.create_app();"
        "print([p for p in app.openapi()['paths'] if 'api/v1' in p])",
    )
    assert probe.returncode == 0, probe.stderr
    assert "/api/v1/orders/ping" in probe.stdout


def test_startapp_custom_dir_is_registered(tmp_path) -> None:
    assert _run(["startproject", "demo", "--dir", str(tmp_path)]).returncode == 0
    result = _run(["startapp", "billing", "--dir", "packages"], cwd=tmp_path / "demo")
    assert result.returncode == 0, result.stderr

    router_text = (tmp_path / "demo" / "router.py").read_text()
    assert '"packages"' in router_text
    assert (tmp_path / "demo" / "packages" / "__init__.py").exists()

    probe = _probe(
        tmp_path,
        "import demo.app as m; app=m.create_app();"
        "print([p for p in app.openapi()['paths'] if 'api/v1' in p])",
    )
    assert probe.returncode == 0, probe.stderr
    assert "/api/v1/billing/ping" in probe.stdout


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
        "import asyncio, httpx, demo.app as m\n"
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
    """startproject 的 models.py 是迁移入口：导入模型才能建表。"""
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
    migrations = list((project / "migrations").glob("*.py"))
    assert migrations
    assert "order_demo" in migrations[0].read_text(encoding="utf-8")


def test_check_builds_project_routes_and_reports_import_failure(tmp_path) -> None:
    project = tmp_path / "demo"
    assert _run(["startproject", "demo", "--dir", str(tmp_path)]).returncode == 0
    assert _run(["startapp", "orders"], cwd=project).returncode == 0

    ok = _run(["check"], cwd=project)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert "demo.app:create_app" in ok.stdout
    assert "个路径" in ok.stdout

    (project / "apps" / "orders" / "api" / "broken.py").write_text(
        'raise RuntimeError("router 导入失败")\n', encoding="utf-8"
    )
    broken = _run(["check"], cwd=project)
    assert broken.returncode == 1
    assert "项目应用" in broken.stdout
    assert "FAIL" in broken.stdout
