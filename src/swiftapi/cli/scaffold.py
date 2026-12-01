"""Django 风格脚手架：startproject / startapp。

与 `new project`（示例业务模板）的区别：这里生成的是**空项目骨架**，
目录结构对齐 Django（apps/conf/common/logs/script/nginx），并带三级路由。
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import typer
from rich.console import Console

scaffold_app = typer.Typer(help="Django 风格脚手架：项目 / 应用", no_args_is_help=True)
console = Console()

PROJECT_TEMPLATE = "project_skeleton"
APP_TEMPLATE = "app_skeleton"


def _template_root(kind: str) -> Path:
    from importlib.resources import files

    return Path(str(files("swiftapi.templates").joinpath(kind)))


def _render(text: str, replacements: dict[str, str]) -> str:
    for key, value in replacements.items():
        text = text.replace(key, value)
    return text


def _copy_template(
    source: Path, destination: Path, replacements: dict[str, str]
) -> int:
    written = 0
    for entry in sorted(source.rglob("*")):
        if entry.is_dir():
            continue
        relative = entry.relative_to(source)
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if entry.suffix in {".py", ".md", ".example", ".conf", ".sh"} or entry.name.startswith(".env"):
            target.write_text(_render(entry.read_text(encoding="utf-8"), replacements), encoding="utf-8")
        else:
            target.write_bytes(entry.read_bytes())
        if entry.suffix == ".sh":
            # 文本写回会丢掉模板里的执行位：生成后没人能直接 ./script/start.sh
            target.chmod(0o755)
        written += 1
    return written


def _clean_pycache(root: Path) -> None:
    for cache in root.rglob("__pycache__"):
        for file in cache.glob("*"):
            file.unlink(missing_ok=True)
        cache.rmdir()


def _check_compiles(destination: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "compileall", "-q", str(destination)],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        console.print(f"[red]生成物编译失败：{result.stderr}[/red]")
        raise typer.Exit(code=1)


def _find_project_root(start: Path) -> Path | None:
    for candidate in [start, *start.parents]:
        if (candidate / "conf" / "settings.py").is_file():
            return candidate
    return None


@scaffold_app.command("startproject")
def startproject(
    name: str = typer.Argument(..., help="项目名（同时作为包名）"),
    directory: Path = typer.Option(Path("."), "--dir", "-d", help="生成到哪个目录"),
    force: bool = typer.Option(False, "--force", help="目标存在时覆盖"),
) -> None:
    """生成项目骨架：apps/conf/common/logs/script/nginx + app.py/start.py/router.py。"""
    if not name.isidentifier():
        console.print(f"[red]非法项目名: {name!r}（需符合 Python 标识符）[/red]")
        raise typer.Exit(code=1)

    destination = Path(directory) / name
    if destination.exists() and not force:
        console.print(f"[red]目录已存在: {destination}（加 --force 覆盖）[/red]")
        raise typer.Exit(code=1)

    destination.mkdir(parents=True, exist_ok=True)
    written = _copy_template(
        _template_root(PROJECT_TEMPLATE), destination, {"__PROJECT__": name}
    )
    (destination / "logs").mkdir(exist_ok=True)
    _check_compiles(destination)
    _clean_pycache(destination)

    console.print(f"[green]已生成项目[/green] {destination}（{written} 个文件）")
    console.print(
        "下一步：\n"
        f"  cd {destination}\n"
        f"  swift-api startapp demo           # 加一个应用\n"
        f"  python start.py --reload          # 启动（默认 8001）"
    )


@scaffold_app.command("startapp")
def startapp(
    name: str = typer.Argument(..., help="应用名"),
    app_dir: str = typer.Option("apps", "--dir", "-d", help="应用目录（相对项目根）"),
    path: Path = typer.Option(Path("."), "--path", "-p", help="项目根目录（默认自动查找）"),
    force: bool = typer.Option(False, "--force", help="应用已存在时覆盖"),
) -> None:
    """在项目的应用目录下生成 api/crud/model/schema/service + router.py。"""
    if not name.isidentifier():
        console.print(f"[red]非法应用名: {name!r}[/red]")
        raise typer.Exit(code=1)

    root = _find_project_root(Path(path).resolve())
    if root is None:
        console.print("[red]找不到项目根（需要包含 conf/settings.py）[/red]")
        raise typer.Exit(code=1)

    project_name = root.name
    destination = root / app_dir / name
    if destination.exists() and not force:
        console.print(f"[red]应用已存在: {destination}[/red]")
        raise typer.Exit(code=1)

    destination.mkdir(parents=True, exist_ok=True)
    written = _copy_template(
        _template_root(APP_TEMPLATE),
        destination,
        {"__PROJECT__": project_name, "__APP__": name, "__APPS_DIR__": app_dir},
    )
    # 自定义目录（如 packages/）需要包初始化文件，否则 router 扫描时 import 失败
    package_init = root / app_dir / "__init__.py"
    if not package_init.exists():
        package_init.parent.mkdir(parents=True, exist_ok=True)
        package_init.write_text(f'"""{app_dir} 应用目录。"""\n', encoding="utf-8")

    # 登记到项目 router.py 的 APP_DIRS（只加一次）
    router_file = root / "router.py"
    if router_file.is_file():
        content = router_file.read_text(encoding="utf-8")
        match = re.search(r"APP_DIRS: tuple\[str, \.\.\.\] = \(([^)]*)\)", content)
        if match and f'"{app_dir}"' not in match.group(1):
            dirs = [item.strip() for item in match.group(1).split(",") if item.strip()]
            dirs.append(f'"{app_dir}"')
            content = content[: match.start(1)] + ", ".join(dirs) + ")" + content[match.end() :]
            router_file.write_text(content, encoding="utf-8")
            console.print(f"[green]已登记[/green] APP_DIRS += {app_dir}")

    _check_compiles(destination)
    _clean_pycache(root)
    console.print(f"[green]已生成应用[/green] {destination}（{written} 个文件）")
    console.print(
        f"路由已自动挂载：GET /api/v1/{name}/ping\n"
        f"测试：curl localhost:8001/api/v1/{name}/ping"
    )
