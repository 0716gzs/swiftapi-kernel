"""`swiftapi new project`：生成物必须可导入、可装配。"""

from __future__ import annotations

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
    assert (package / "app.py").exists()
    assert (package / "models.py").exists()
    assert (package / "README.md").exists()
    assert "__PROJECT__" not in (package / "app.py").read_text()

    env = {**os.environ, "PYTHONPATH": str(tmp_path)}
    check = subprocess.run(
        [sys.executable, "-c", "import demo.app; demo.app.create_app()"],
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
