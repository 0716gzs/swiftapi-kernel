"""Django 风格脚手架：startproject / startapp。

生成的是**项目骨架 + 一个能跑的示例应用**：`apps/` 下每个子包 = 一个 app
（api / schema / service / crud / model），项目级路由自动扫描，不需要登记。
"""

from __future__ import annotations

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


def _copy_template(source: Path, destination: Path, replacements: dict[str, str]) -> int:
    written = 0
    for entry in sorted(source.rglob("*")):
        if entry.is_dir():
            continue
        relative = Path(_render(str(entry.relative_to(source)), replacements))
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
    """项目根：`core/settings.py`（当前布局）或 `conf/settings.py`（0.1.x 旧布局）。"""
    for candidate in [start, *start.parents]:
        if (candidate / "core" / "settings.py").is_file():
            return candidate
        if (candidate / "conf" / "settings.py").is_file():
            return candidate
        if (candidate / "settings.py").is_file() and (candidate / "main.py").is_file():
            return candidate
    return None


def _singular(name: str) -> str:
    """orders → order；categories → category；其余原样。"""
    if name.endswith("ies") and len(name) > 3:
        return f"{name[:-3]}y"
    if name.endswith("s") and not name.endswith("ss"):
        return name[:-1]
    return name


def _camel(name: str) -> str:
    return "".join(part.capitalize() for part in name.split("_") if part)


def _register_model(root: Path, import_path: str, model: str) -> bool:
    """把新模型登记到项目 `models.py`，否则迁移扫不到。"""
    models_file = root / "models.py"
    if not models_file.is_file():
        return False
    text = models_file.read_text(encoding="utf-8")
    line = f"from {import_path} import {model}  # noqa: F401"
    if line in text:
        return False
    models_file.write_text(text.rstrip("\n") + f"\n{line}\n", encoding="utf-8")
    return True


def generate_project(name: str, directory: Path, *, force: bool = False) -> Path:
    """把内置模板渲染成 `<directory>/<name>/`，返回项目根。`new project` 与 `startproject` 共用。"""
    if not name.isidentifier():
        console.print(f"[red]非法项目名: {name!r}（需符合 Python 标识符）[/red]")
        raise typer.Exit(code=1)

    destination = Path(directory) / name
    if destination.exists() and not force:
        console.print(f"[red]目录已存在: {destination}（加 --force 覆盖）[/red]")
        raise typer.Exit(code=1)

    destination.mkdir(parents=True, exist_ok=True)
    written = _copy_template(_template_root(PROJECT_TEMPLATE), destination, {"__PROJECT__": name})
    _check_compiles(destination)
    _clean_pycache(destination)
    console.print(f"[green]已生成项目[/green] {destination}（{written} 个文件）")
    return destination


def _ensure_apps_package(root: Path, apps_dir: Path) -> None:
    """`apps/` 必须是一个包，并且带项目级 router（自动扫描 app）。"""
    init = apps_dir / "__init__.py"
    if not init.exists():
        init.write_text('"""业务应用集合：每个子包 = 一个 app。"""\n', encoding="utf-8")

    router = apps_dir / "router.py"
    if not router.exists():
        source = _template_root(PROJECT_TEMPLATE) / "apps" / "router.py"
        if source.is_file():
            router.write_text(
                _render(source.read_text(encoding="utf-8"), {"__PROJECT__": root.name}),
                encoding="utf-8",
            )


@scaffold_app.command("startproject")
def startproject(
    name: str = typer.Argument(..., help="项目名（同时作为包名）"),
    directory: Path = typer.Option(Path("."), "--dir", "-d", help="生成到哪个目录"),
    force: bool = typer.Option(False, "--force", help="目标存在时覆盖"),
) -> None:
    """生成项目骨架：main.py + core/database/common/middleware/utils/log/tests + apps/。"""
    destination = generate_project(name, Path(directory), force=force)
    console.print(
        "下一步：\n"
        f"  cd {destination}\n"
        f"  swiftapi db revision --models {name}.models -m init --dir migrations\n"
        f"  swiftapi db upgrade --dir migrations\n"
        f"  python main.py --reload"
    )


@scaffold_app.command("startapp")
def startapp(
    name: str = typer.Argument(..., help="应用名"),
    path: Path = typer.Option(Path("."), "--path", "-p", help="项目根目录（默认自动查找）"),
    force: bool = typer.Option(False, "--force", help="应用已存在时覆盖"),
) -> None:
    """在 apps/ 下生成 api/schema/service/crud/model + router.py。

    当前目录没有 `apps/` 时会先创建它（含 `__init__.py` 与项目级 router），
    再把应用建到 `apps/<name>`。
    """
    if not name.isidentifier():
        console.print(f"[red]非法应用名: {name!r}[/red]")
        raise typer.Exit(code=1)

    root = _find_project_root(Path(path).resolve())
    if root is None:
        console.print("[red]找不到项目根（需要包含 core/settings.py）[/red]")
        raise typer.Exit(code=1)

    apps_dir = root / "apps"
    destination = apps_dir / name
    if destination.exists() and not force:
        console.print(f"[red]应用已存在: {destination}[/red]")
        raise typer.Exit(code=1)

    apps_dir.mkdir(parents=True, exist_ok=True)
    _ensure_apps_package(root, apps_dir)

    destination.mkdir(parents=True, exist_ok=True)
    entity = _singular(name)
    replacements = {
        "__PROJECT__": root.name,
        "__APP__": name,
        "__ENTITY__": entity,
        "__ENTITY_CLASS__": _camel(entity),
        "__TABLE__": name,
    }
    written = _copy_template(_template_root(APP_TEMPLATE), destination, replacements)
    _register_model(
        root,
        f"{root.name}.apps.{name}.model.{entity}",
        _camel(entity),
    )

    _check_compiles(destination)
    _clean_pycache(root)
    console.print(f"[green]已生成应用[/green] {destination}（{written} 个文件）")
    console.print(
        f"路由已自动挂载：/api/v1/{name}（CRUD）、/api/v1/{name}/ping\n"
        f"试一下：curl -X POST localhost:8001/api/v1/{name} "
        f"-H 'Content-Type: application/json' -d '{{\"name\": \"demo\"}}'"
    )
