"""CLI 入口自检：`swiftapi` 脚本是否真的在 PATH 上。

pip 的 console script 落在"当前环境 / 用户"的 bin 目录里，而该目录不一定在 PATH 上
（典型场景：Homebrew Python + `pip install --user` → `~/Library/Python/3.12/bin`）。
这是首次使用最常见的坑：包装成功了，命令却 `command not found`。

这里只做判定与提示，不修改任何用户环境；真正的兜底是 `python -m swiftapi`。
"""

from __future__ import annotations

import os
import shutil
import sys
import sysconfig
from dataclasses import dataclass
from pathlib import Path

COMMAND = "swiftapi"
ALIAS = "swift-api"
FALLBACK = "python -m swiftapi"
TOOL_INSTALL = "uv tool install swiftapi-kernel"


def _script_names() -> tuple[str, ...]:
    """console script 的文件名（Windows 带 .exe）。"""
    if os.name == "nt":
        return (f"{COMMAND}.exe", f"{ALIAS}.exe")
    return (COMMAND, ALIAS)


def _normalize(directory: Path) -> str:
    """比较 PATH 用绝对路径；解析失败（权限/悬空软链）就退回原样。"""
    try:
        return str(directory.resolve())
    except OSError:  # pragma: no cover - 极端文件系统错误
        return str(directory)


def _candidate_script_dirs() -> list[Path]:
    """pip 可能写入脚本的目录：当前环境、用户级安装、pipx/uv tool 的落点。"""
    scheme = "nt_user" if os.name == "nt" else "posix_user"
    candidates: list[Path] = []
    for raw in (
        sysconfig.get_path("scripts"),
        sysconfig.get_path("scripts", scheme),
        str(Path.home() / ".local" / "bin"),
    ):
        if not raw:
            continue
        directory = Path(raw)
        if directory not in candidates:
            candidates.append(directory)
    return candidates


def _path_entries() -> set[str]:
    return {_normalize(Path(raw)) for raw in os.environ.get("PATH", "").split(os.pathsep) if raw}


@dataclass(frozen=True)
class EntrypointStatus:
    """命令行入口的落点与可见性。"""

    on_path: str | None
    """`shutil.which("swiftapi")` 的结果；None 表示命令不在 PATH 上。"""

    orphans: tuple[Path, ...]
    """装了脚本、但目录不在 PATH 上的那些 bin 目录。"""

    @property
    def ok(self) -> bool:
        return self.on_path is not None


def _is_tool_env(directory: Path) -> bool:
    """uv tool / pipx 的隔离环境：对外入口是 `~/.local/bin` 的软链，不建议把这个 bin 加进 PATH。"""
    parts = set(directory.parts)
    return {"uv", "tools"} <= parts or "pipx" in parts


def entrypoint_status() -> EntrypointStatus:
    """探测 `swiftapi` 命令当前是否可执行。"""
    visible = _path_entries()
    names = _script_names()
    orphans: list[Path] = []
    for directory in _candidate_script_dirs():
        if _normalize(directory) in visible or _is_tool_env(directory):
            continue
        if any((directory / name).exists() for name in names):
            orphans.append(directory)
    return EntrypointStatus(on_path=shutil.which(COMMAND), orphans=tuple(orphans))


def _venv_activation_hint(directory: Path) -> str | None:
    """脚本就在"当前这个虚拟环境"里，只是环境没激活 —— 给激活命令而不是改 PATH。"""
    if sys.prefix == sys.base_prefix:
        return None
    env_scripts = Path(sysconfig.get_path("scripts"))
    if _normalize(env_scripts) != _normalize(directory):
        return None
    activate = Path(sys.prefix) / ("Scripts" if os.name == "nt" else "bin") / "activate"
    return f"  修复：先激活该虚拟环境 —— source {activate}"


def _path_fix_line(directory: Path) -> str:
    if os.name == "nt":  # pragma: no cover - 平台分支
        return f'  setx PATH "%PATH%;{directory}"'
    return f'  export PATH="{directory}:$PATH"'


def entrypoint_hint() -> str | None:
    """命令不在 PATH 上时返回可执行的修复建议；一切正常时返回 None。"""
    status = entrypoint_status()
    if status.ok:
        return None
    lines = [
        f"[swiftapi] `{COMMAND}` 不在 PATH 上，所以直接敲 `{COMMAND} ...` 会 command not found。"
    ]
    if status.orphans:
        directory = status.orphans[0]
        lines.append(f"  已安装的脚本：{directory / COMMAND}")
        activation = _venv_activation_hint(directory)
        if activation is not None:
            lines.append(activation)
        else:
            lines.append("  永久修复：把下面一行加进 ~/.zshrc（或 ~/.bashrc）后重开终端")
            lines.append(_path_fix_line(directory))
    lines.append(f"  现在就能用：{FALLBACK} <命令>")
    lines.append(f"  免配置安装：{TOOL_INSTALL}（脚本落到 ~/.local/bin，通常已在 PATH 上）")
    return "\n".join(lines)


def warn_if_entrypoint_missing() -> None:
    """仅在 `python -m swiftapi` 且命令不可见时提示一次（写 stderr，不污染管道输出）。"""
    if not sys.stderr.isatty():
        return
    invoked = Path(sys.argv[0] or "").name
    if invoked not in {"__main__.py", "__main__.pyc"}:
        return
    hint = entrypoint_hint()
    if hint is not None:
        print(hint, file=sys.stderr)
