"""`swiftapi new project`：生成物必须可导入、可装配、可迁移。"""

from __future__ import annotations

import json
import os
import subprocess
import sys

from swiftapi.cli.main import app  # noqa: F401 - 确保 CLI 可导入


def _run(args: list[str], cwd: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "swiftapi.cli.main", *args],
        capture_output=True,
        text=True,
        cwd=cwd,
        check=False,
    )


def test_new_project_is_importable(tmp_path) -> None:
    result = _run(["new", "project", "demo", "--path", str(tmp_path)])
    assert result.returncode == 0, result.stderr

    package = tmp_path / "demo"
    assert (package / "main.py").exists()
    assert (package / "models.py").exists()
    assert (package / "core" / "settings.py").exists()
    assert (package / "apps" / "admin" / "api" / "user.py").exists()
    assert (package / "README.md").exists()
    assert "__PROJECT__" not in (package / "main.py").read_text()
    assert not list(package.rglob("__pycache__")), "生成物不应带 __pycache__"

    env = {**os.environ, "PYTHONPATH": str(tmp_path)}
    check = subprocess.run(
        [sys.executable, "-c", "import demo.main; demo.main.create_app()"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert check.returncode == 0, check.stderr


def test_new_project_refuses_existing_dir(tmp_path) -> None:
    (tmp_path / "dup").mkdir()
    result = _run(["new", "project", "dup", "--path", str(tmp_path)])
    assert result.returncode == 1
    assert "已存在" in result.stdout + result.stderr


def test_new_project_cli_works_in_project_root(tmp_path) -> None:
    """标准开发循环：在 new project 生成的根目录直接跑 CLI。"""
    assert _run(["new", "project", "demo", "--path", str(tmp_path)]).returncode == 0
    project = tmp_path / "demo"

    shown = _run(["config", "show", "--json"], cwd=str(project))
    assert shown.returncode == 0, shown.stderr
    payload = json.loads(shown.stdout)
    assert payload["settings"]["app"]["name"] == "demo"

    revised = _run(
        ["db", "revision", "--models", "demo.models", "-m", "init", "--dir", "migrations"],
        cwd=str(project),
    )
    assert revised.returncode == 0, revised.stdout + revised.stderr
    assert list((project / "migrations").glob("*.py"))

    spec_path = project / "spec.json"
    exported = _run(["openapi", "spec", "--out", str(spec_path)], cwd=str(project))
    assert exported.returncode == 0, exported.stdout + exported.stderr
    paths = json.loads(spec_path.read_text(encoding="utf-8"))["paths"]
    # 后台管理（apps/admin）不进 /docs
    assert not [path for path in paths if path.startswith("/api/v1/admin")]
    assert "/version" in paths
