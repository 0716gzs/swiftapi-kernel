"""`swiftapi new endpoint`：生成即可装配、默认 501。"""

from __future__ import annotations

import os
import subprocess
import sys


def _run(args: list[str], cwd=None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "swiftapi.cli.main", *args],
        capture_output=True,
        text=True,
        cwd=cwd,
        check=False,
    )


def test_endpoint_is_auto_registered(tmp_path) -> None:
    assert _run(["new", "project", "demo", "--path", str(tmp_path)]).returncode == 0

    created = _run(
        [
            "new",
            "endpoint",
            "assign_ticket",
            "--project",
            "demo",
            "--path",
            str(tmp_path),
            "--method",
            "POST",
            "--route",
            "/tickets/{ticket_id}/assign",
            "--prefix",
            "/tickets",
            "--permission",
            "demo:write",
        ]
    )
    assert created.returncode == 0, created.stderr

    target = tmp_path / "demo" / "endpoints" / "assign_ticket.py"
    assert target.exists()
    assert "FeatureNotImplemented" in target.read_text()

    env = {**os.environ, "PYTHONPATH": str(tmp_path)}
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            "import demo.main as m;"
            "app = m.create_app();"
            "print(sorted(app.openapi()['paths']))",
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert probe.returncode == 0, probe.stderr
    assert "/tickets/{ticket_id}/assign" in probe.stdout


def test_endpoint_refuses_duplicate(tmp_path) -> None:
    _run(["new", "project", "dup", "--path", str(tmp_path)])
    first = _run(["new", "endpoint", "ping", "--project", "dup", "--path", str(tmp_path)])
    assert first.returncode == 0
    second = _run(["new", "endpoint", "ping", "--project", "dup", "--path", str(tmp_path)])
    assert second.returncode == 1
    assert "已存在" in second.stdout + second.stderr


def test_endpoint_rejects_unknown_project(tmp_path) -> None:
    result = _run(["new", "endpoint", "x", "--project", "nope", "--path", str(tmp_path)])
    assert result.returncode == 1
    assert "找不到项目目录" in result.stdout + result.stderr


def test_endpoint_into_django_app(tmp_path) -> None:
    """`--app` 把端点生成到 apps/<app>/api/，由应用级 router 自动装配。"""
    project = tmp_path / "demo"
    assert _run(["startproject", "demo", "--dir", str(tmp_path)]).returncode == 0
    assert _run(["startapp", "orders"], cwd=project).returncode == 0

    created = _run(
        [
            "new",
            "endpoint",
            "assign_order",
            "--project",
            "demo",
            "--path",
            str(tmp_path),
            "--app",
            "orders",
            "--method",
            "POST",
            "--route",
            "/{order_id}/assign",
            "--permission",
            "demo:write",
        ]
    )
    assert created.returncode == 0, created.stdout + created.stderr

    target = project / "apps" / "orders" / "api" / "assign_order.py"
    assert target.exists()
    assert "FeatureNotImplemented" in target.read_text()

    env = {**os.environ, "PYTHONPATH": str(tmp_path)}
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            "import demo.main as m; app=m.create_app();"
            "print(sorted(p for p in app.openapi()['paths'] if 'api/v1' in p))",
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert probe.returncode == 0, probe.stderr
    assert "/api/v1/orders/{order_id}/assign" in probe.stdout


def test_endpoint_app_must_exist(tmp_path) -> None:
    assert _run(["startproject", "demo", "--dir", str(tmp_path)]).returncode == 0
    result = _run(
        [
            "new",
            "endpoint",
            "x",
            "--project",
            "demo",
            "--path",
            str(tmp_path),
            "--app",
            "missing",
        ]
    )
    assert result.returncode == 1
    assert "找不到应用目录" in result.stdout + result.stderr
