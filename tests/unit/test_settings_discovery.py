"""配置自动发现：在项目根目录跑 CLI 不必再写 `-s`。"""

from __future__ import annotations

import textwrap
from pathlib import Path

from swiftapi.config.settings import discover_settings_module, load_settings


def _make_project(root: Path, name: str = "demo") -> Path:
    project = root / name
    (project / "conf").mkdir(parents=True)
    (project / "__init__.py").write_text("", encoding="utf-8")
    (project / "conf" / "__init__.py").write_text("", encoding="utf-8")
    (project / "conf" / "settings.py").write_text(
        textwrap.dedent(
            """
            settings = {
                "app": {"name": "discovered-app", "env": "test"},
                "database": {"url": "sqlite+aiosqlite:///./found.db"},
                "docs": {"enabled": False},
            }
            """
        ),
        encoding="utf-8",
    )
    return project


def test_discovers_project_settings(tmp_path: Path, monkeypatch) -> None:
    project = _make_project(tmp_path)
    monkeypatch.chdir(project)

    found = discover_settings_module()
    assert found is not None
    assert found[0] == "demo.conf.settings"

    settings = load_settings()
    assert settings.app.name == "discovered-app"
    assert "found.db" in settings.database.url.get_secret_value()


def test_returns_none_outside_project(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert discover_settings_module() is None


def test_explicit_module_wins(tmp_path: Path, monkeypatch) -> None:
    _make_project(tmp_path)
    monkeypatch.chdir(tmp_path)
    settings = load_settings("demo.conf.settings")
    assert settings.app.name == "discovered-app"


def test_source_info_is_recorded(tmp_path: Path, monkeypatch) -> None:
    from swiftapi.config.settings import active_settings_source, describe_database

    project = _make_project(tmp_path)
    monkeypatch.chdir(project)
    settings = load_settings()

    source = active_settings_source()
    assert source["module"] == "demo.conf.settings"
    assert source["discovered"] is True
    assert source["from_env"] is False
    assert str(project) in str(source["database"])

    described = describe_database(settings)
    assert described.startswith("sqlite ")
    described_path = Path(described.split(" ", 1)[1])
    assert described_path.resolve() == (project / "found.db").resolve()


def test_cli_config_show_reports_source(tmp_path: Path) -> None:
    import json
    import os
    import subprocess
    import sys

    project = _make_project(tmp_path)
    result = subprocess.run(
        [sys.executable, "-m", "swiftapi.cli.main", "config", "show", "--json"],
        cwd=project,
        env={**os.environ, "PYTHONPATH": str(tmp_path)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["source"]["module"] == "demo.conf.settings"
    assert payload["settings"]["app"]["name"] == "discovered-app"


def test_discovers_core_settings_layout(tmp_path: Path, monkeypatch) -> None:
    """当前脚手架布局：<pkg>/core/settings.py + main.py。"""
    project = tmp_path / "modern"
    (project / "core").mkdir(parents=True)
    (project / "__init__.py").write_text("", encoding="utf-8")
    (project / "core" / "__init__.py").write_text("", encoding="utf-8")
    (project / "main.py").write_text("", encoding="utf-8")
    (project / "core" / "settings.py").write_text(
        'settings = {"app": {"name": "core-app", "env": "test"}, "docs": {"enabled": False}}',
        encoding="utf-8",
    )
    monkeypatch.chdir(project)

    found = discover_settings_module()
    assert found is not None
    assert found[0] == "modern.core.settings"
    settings = load_settings()
    assert settings.app.name == "core-app"


def test_discovers_flat_project_layout(tmp_path: Path, monkeypatch) -> None:
    """`new project` 布局：<pkg>/settings.py + app.py（没有 conf/）。"""
    project = tmp_path / "flat"
    project.mkdir()
    (project / "__init__.py").write_text("", encoding="utf-8")
    (project / "app.py").write_text("", encoding="utf-8")
    (project / "settings.py").write_text(
        'settings = {"app": {"name": "flat-app", "env": "test"}, "docs": {"enabled": False}}',
        encoding="utf-8",
    )
    monkeypatch.chdir(project)

    found = discover_settings_module()
    assert found is not None
    assert found[0] == "flat.settings"
    settings = load_settings()
    assert settings.app.name == "flat-app"
