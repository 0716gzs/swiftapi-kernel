"""`swiftapi new project`：生成一个能直接跑的项目骨架（apps/ 布局）。

与 `startproject` 共用同一套模板；`new` 下还挂着 `resource` / `endpoint` 生成器。
"""

from __future__ import annotations

from pathlib import Path

import typer
from rich.console import Console

from swiftapi.cli.endpoint import create_endpoint
from swiftapi.cli.resource import create_resource
from swiftapi.cli.scaffold import generate_project

new_app = typer.Typer(help="脚手架：生成项目骨架", no_args_is_help=True)
new_app.command("endpoint")(create_endpoint)
new_app.command("resource")(create_resource)
console = Console()


@new_app.command("project")
def project(
    name: str = typer.Argument(..., help="项目包名（小写下划线）"),
    path: Path = typer.Option(Path("."), "--path", "-p", help="生成到哪个目录"),
    force: bool = typer.Option(False, "--force", help="目标已存在时覆盖"),
) -> None:
    """生成项目骨架：main.py + core/database/common/middleware/utils/log/tests + apps/。"""
    destination = generate_project(name, path, force=force)
    console.print(
        "下一步：\n"
        f"  cd {destination}\n"
        f"  swiftapi db revision --models {name}.models -m init --dir migrations\n"
        f"  swiftapi db upgrade --dir migrations\n"
        f"  python main.py --reload          # 文档 http://127.0.0.1:8001/docs"
    )
