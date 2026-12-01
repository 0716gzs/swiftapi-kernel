"""CLI 入口自检：脚本是否在 PATH 上、`python -m swiftapi` 兜底是否可用。"""

from __future__ import annotations

import io
import os
import subprocess
import sys
from pathlib import Path

import pytest
from rich.table import Table

from swiftapi.cli import entrypoint
from swiftapi.cli import main as main_module
from swiftapi.cli.entrypoint import EntrypointStatus, entrypoint_hint, entrypoint_status


def _fake_script(directory: Path, name: str = "swiftapi") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    script = directory / name
    script.write_text("#!/bin/sh\n", encoding="utf-8")
    script.chmod(0o755)
    return script


def test_status_ok_when_script_on_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    script = _fake_script(tmp_path / "bin")
    monkeypatch.setenv("PATH", f"{script.parent}{os.pathsep}/usr/bin")
    monkeypatch.setattr(entrypoint, "_candidate_script_dirs", lambda: [script.parent])

    status = entrypoint_status()

    assert status.ok is True
    assert status.on_path == str(script)
    assert status.orphans == ()
    assert entrypoint_hint() is None


def test_status_reports_orphan_script_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """脚本装好了、但目录不在 PATH 上 —— 正是 `command not found` 的成因。"""
    script = _fake_script(tmp_path / "Library" / "Python" / "3.12" / "bin")
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.setattr(entrypoint, "_candidate_script_dirs", lambda: [script.parent])

    status = entrypoint_status()
    hint = entrypoint_hint()

    assert status.ok is False
    assert status.orphans == (script.parent,)
    assert hint is not None
    assert str(script) in hint
    assert f'export PATH="{script.parent}:$PATH"' in hint
    assert "python -m swiftapi" in hint
    assert "uv tool install swiftapi-kernel" in hint


def test_hint_skips_path_line_when_script_not_found(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.setattr(entrypoint, "_candidate_script_dirs", lambda: [tmp_path / "empty"])

    hint = entrypoint_hint()

    assert hint is not None
    assert "已安装的脚本" not in hint
    assert "python -m swiftapi" in hint


def test_tool_env_dirs_are_not_suggested(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """uv tool 的隔离环境 bin 不该被建议加进 PATH（对外入口是 ~/.local/bin）。"""
    tool_bin = tmp_path / ".local" / "share" / "uv" / "tools" / "swiftapi-kernel" / "bin"
    _fake_script(tool_bin)
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.setattr(entrypoint, "_candidate_script_dirs", lambda: [tool_bin])

    status = entrypoint_status()
    hint = entrypoint_hint()

    assert status.orphans == ()
    assert hint is not None
    assert "export PATH" not in hint
    assert "uv tool install swiftapi-kernel" in hint


def test_hint_suggests_activating_venv(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    venv_bin = tmp_path / "venv" / "bin"
    _fake_script(venv_bin)
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.setattr(entrypoint, "_candidate_script_dirs", lambda: [venv_bin])
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "venv"))
    monkeypatch.setattr(sys, "base_prefix", str(tmp_path / "base"))
    monkeypatch.setattr(entrypoint.sysconfig, "get_path", lambda *a, **kw: str(venv_bin))

    hint = entrypoint_hint()

    assert hint is not None
    assert "activate" in hint
    assert "export PATH" not in hint


def test_warn_is_silent_for_console_script(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`swiftapi ...` 这种正常调用不该打印任何提示。"""
    monkeypatch.setattr(sys, "argv", ["/usr/local/bin/swiftapi", "version"])

    entrypoint.warn_if_entrypoint_missing()

    assert capsys.readouterr().err == ""


def test_warn_prints_for_module_entrypoint(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Tty(io.StringIO):
        def isatty(self) -> bool:
            return True

    stream = _Tty()
    monkeypatch.setattr(sys, "stderr", stream)
    monkeypatch.setattr(sys, "argv", ["/opt/x/swiftapi/__main__.py", "version"])
    monkeypatch.setattr(
        entrypoint,
        "entrypoint_status",
        lambda: EntrypointStatus(on_path=None, orphans=(Path("/opt/x/bin"),)),
    )

    entrypoint.warn_if_entrypoint_missing()

    assert "command not found" in stream.getvalue()


def test_check_row_marks_missing_entrypoint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        main_module,
        "entrypoint_status",
        lambda: EntrypointStatus(on_path=None, orphans=(Path("/opt/x/bin"),)),
    )
    table = Table()

    main_module._check_entrypoint(table)

    assert table.row_count == 1


def test_module_entrypoint_runs() -> None:
    """`python -m swiftapi` 必须能直接跑（不依赖 console script 在 PATH 上）。"""
    completed = subprocess.run(
        [sys.executable, "-m", "swiftapi", "--help"],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    assert "swiftapi" in completed.stdout.lower()
