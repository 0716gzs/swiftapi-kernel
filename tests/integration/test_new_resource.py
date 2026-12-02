"""`swiftapi new resource`：生成的 CRUD 竖切必须自带**能跑通的测试**。"""

from __future__ import annotations

import os
import subprocess
import sys


def _run(args: list[str], cwd=None, env=None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", *args],
        capture_output=True,
        text=True,
        cwd=cwd,
        env=env,
        check=False,
    )


def test_generated_resource_has_passing_tests(tmp_path) -> None:
    assert _run(["swiftapi.cli.main", "new", "project", "shop", "--path", str(tmp_path)]).returncode == 0

    created = _run(
        ["swiftapi.cli.main", "new", "resource", "order", "--project", "shop", "--path", str(tmp_path)]
    )
    assert created.returncode == 0, created.stderr

    package = tmp_path / "shop" / "resources" / "order"
    assert "idempotency" in (package / "router.py").read_text()
    assert {path.name for path in package.iterdir()} >= {
        "model.py",
        "schemas.py",
        "service.py",
        "router.py",
        "test_api.py",
    }

    env = {**os.environ, "PYTHONPATH": str(tmp_path)}
    result = _run(
        ["pytest", "shop/resources/order/test_api.py", "-q", "-p", "no:cacheprovider"],
        cwd=tmp_path,
        env=env,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "3 passed" in result.stdout


def test_generated_resource_without_idempotency(tmp_path) -> None:
    assert _run(["swiftapi.cli.main", "new", "project", "shop", "--path", str(tmp_path)]).returncode == 0
    created = _run(
        [
            "swiftapi.cli.main",
            "new",
            "resource",
            "order",
            "--project",
            "shop",
            "--path",
            str(tmp_path),
            "--no-idempotency",
        ]
    )
    assert created.returncode == 0, created.stderr

    router = (tmp_path / "shop" / "resources" / "order" / "router.py").read_text()
    assert "idempotency" not in router
    assert "<plain>" not in router and "<idempotency>" not in router

    env = {**os.environ, "PYTHONPATH": str(tmp_path)}
    result = _run(
        ["pytest", "shop/resources/order/test_api.py", "-q", "-p", "no:cacheprovider"],
        cwd=tmp_path,
        env=env,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "2 passed" in result.stdout


def test_generated_resource_into_django_app(tmp_path) -> None:
    """`--app` 生成到 apps/<app>/ 分层目录，自动登记模型，测试可直接跑。"""
    project = tmp_path / "demo"
    assert _run(["swiftapi.cli.main", "startproject", "demo", "--dir", str(tmp_path)]).returncode == 0
    assert _run(["swiftapi.cli.main", "startapp", "orders"], cwd=project).returncode == 0

    created = _run(
        [
            "swiftapi.cli.main",
            "new",
            "resource",
            "shipment",
            "--project",
            "demo",
            "--path",
            str(tmp_path),
            "--app",
            "orders",
            "--prefix",
            "shipments",
        ]
    )
    assert created.returncode == 0, created.stdout + created.stderr

    app_root = project / "apps" / "orders"
    for expected in (
        "model/shipment.py",
        "schema/shipment.py",
        "service/shipment.py",
        "api/shipment.py",
        "test_shipment.py",
    ):
        assert (app_root / expected).exists(), expected
    assert "from demo.apps.orders.model.shipment import Shipment" in (
        project / "models.py"
    ).read_text()

    env = {**os.environ, "PYTHONPATH": str(tmp_path)}
    result = _run(
        ["pytest", "apps/orders/test_shipment.py", "-q", "-p", "no:cacheprovider"],
        cwd=project,
        env=env,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "3 passed" in result.stdout

    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            "import demo.main as m; app=m.create_app();"
            "print([p for p in app.openapi()['paths'] if 'shipments' in p])",
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert probe.returncode == 0, probe.stderr
    assert "/api/v1/orders/shipments" in probe.stdout
