"""Django 风格脚手架：startproject / startapp + 三级路由。"""

from __future__ import annotations

import os
import subprocess
import sys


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
