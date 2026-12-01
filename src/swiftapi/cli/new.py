"""`swiftapi new project`：从内置模板生成一个可运行项目（DX G5）。"""

from __future__ import annotations

import shutil
import subprocess
import sys
from importlib.resources import files
from pathlib import Path

import typer
from rich.console import Console

from swiftapi.cli.endpoint import create_endpoint
from swiftapi.cli.resource import create_resource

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
    """复制内置模板并替换包名（模板来自 examples/helpdesk 的最佳实践）。"""
    if not name.isidentifier():
        console.print(f"[red]非法包名: {name!r}（需符合 Python 标识符）[/red]")
        raise typer.Exit(code=1)

    destination = Path(path) / name
    if destination.exists() and not force:
        console.print(f"[red]目录已存在: {destination}（加 --force 覆盖）[/red]")
        raise typer.Exit(code=1)

    # 模板在安装后始终是磁盘上的真实目录（wheel 解包到 site-packages）
    template_root = Path(str(files("swiftapi.templates").joinpath("project")))
    destination.mkdir(parents=True, exist_ok=True)
    written = 0
    for entry in sorted(template_root.rglob("*.py")):
        relative = entry.relative_to(template_root)
        content = (
            entry.read_text(encoding="utf-8")
            .replace("__PROJECT__", name)
            .replace('__module_schema__ = "helpdesk"', f'__module_schema__ = "{name}"')
            .replace("helpdesk:", f"{name}:")
            .replace('"title": "Helpdesk API"', f'"title": "{name} API"')
        )
        target_file = destination / relative
        target_file.parent.mkdir(parents=True, exist_ok=True)
        target_file.write_text(content, encoding="utf-8")
        written += 1

    readme = destination / "README.md"
    readme.write_text(
        f"""# {name}

由 `swiftapi new project` 生成。

```bash
cd {name}

# 建表（在项目根目录执行即可，CLI 会自动发现 {name}/settings.py）
swiftapi db revision --models {name}.models -m "init" --dir migrations
swiftapi db upgrade --dir migrations

# 启动（自动发现 {name}.app:create_app）
swiftapi run --port 8000
```

## 本地签发开发令牌（HS256）

```bash
python -c "
import jwt, uuid, datetime
print(jwt.encode({{'sub': str(uuid.uuid4()), 'roles': ['agent'], 'tid': 'acme',
  'iss': 'swiftapi', 'aud': 'swiftapi',
  'exp': datetime.datetime.now(datetime.UTC) + datetime.timedelta(minutes=30)}},
  '{name}-dev-secret-please-rotate-32', algorithm='HS256'))"
```

```bash
TOKEN=<上面的输出>
curl -H "Authorization: Bearer $TOKEN" localhost:8000/admin
```

- 文档：<http://127.0.0.1:8000/docs>
- 后台：<http://127.0.0.1:8000/admin>（需 JWT，角色 `admin`）
""",
        encoding="utf-8",
    )

    # 语法自检：生成物必须能编译
    check = subprocess.run(
        [sys.executable, "-m", "compileall", "-q", str(destination)],
        capture_output=True,
        text=True,
    )
    if check.returncode != 0:
        console.print(f"[red]生成物编译失败：{check.stderr}[/red]")
        raise typer.Exit(code=1)
    for cache in destination.rglob("__pycache__"):
        shutil.rmtree(cache, ignore_errors=True)

    console.print(f"[green]已生成[/green] {destination}（{written} 个 Python 文件）")
    console.print(
        f"下一步：cd {destination} && swiftapi db revision --models {name}.models "
        f"-m init --dir migrations && swiftapi db upgrade --dir migrations"
    )
    console.print(f"启动：cd {destination} && swiftapi run --port 8000")
