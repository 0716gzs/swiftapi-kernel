"""`swiftapi new endpoint`：在已有项目里加一个接口（DX C6）。

生成物是**自包含**的：schema、router、handler 全在一个文件里，
所以不需要改任何既有文件——`endpoints/__init__.py` 的 `load_routers()`
会在启动时自动装配。
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import typer
from rich.console import Console

endpoint_app = typer.Typer(help="在项目里新增端点", no_args_is_help=True)
console = Console()

_TEMPLATE = '''"""{title}（由 swiftapi new endpoint 生成）。"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from pydantic import Field

from swiftapi.core.errors.base import FeatureNotImplemented
from swiftapi.core.http import Depends, Router
from swiftapi.core.security.principal import Principal, require_permission
from swiftapi.core.validation.base import StrictModel
from swiftapi.db import UnitOfWork

router = Router(prefix="{prefix}", tags=("{tag}",))


class {model}Request(StrictModel):
    """TODO: 按业务补字段。"""

    example: str = Field(min_length=1, max_length=64)


class {model}Response(StrictModel):
    ok: bool


@router.{method}(
    "{path}",
    summary="{title}",
    status_code={status},
    response_model={model}Response,
)
async def {func}(
    payload: {model}Request,
    uow: Annotated[UnitOfWork, Depends("uow")],
    principal: Annotated[Principal, Depends(require_permission("{permission}"))],
) -> {model}Response:
    """TODO: 实现 {func}（当前显式返回 501，而不是假装成功）。"""
    raise FeatureNotImplemented("{func} 尚未实现")
'''


def _camel(name: str) -> str:
    return "".join(part.capitalize() for part in re.split(r"[_\-\s]+", name) if part)


@endpoint_app.command("endpoint")
def create_endpoint(
    name: str = typer.Argument(..., help="端点名（蛇形，如 assign_ticket）"),
    project: str = typer.Option(..., "--project", help="项目包名（如 demo）"),
    path: Path = typer.Option(Path("."), "--path", "-p", help="项目所在父目录"),
    method: str = typer.Option("POST", "--method", help="GET/POST/PUT/PATCH/DELETE"),
    route: str = typer.Option("", "--route", help="路由模板，默认 /<name>"),
    prefix: str = typer.Option("", "--prefix", help="路由前缀，默认 /<name 的复数猜测>"),
    permission: str = typer.Option("", "--permission", help="所需权限，默认 <project>:write"),
    app: str | None = typer.Option(
        None, "--app", help="生成到 <app-dir>/<app>/api/（Django 风格三级路由）"
    ),
    app_dir: str = typer.Option("apps", "--app-dir", help="应用目录（配合 --app）"),
    dry_run: bool = typer.Option(False, "--dry-run", help="只打印，不写文件"),
) -> None:
    """生成一个自包含端点文件（默认 <project>/endpoints/，`--app` 落到应用内）。"""
    project_dir = Path(path) / project
    if not project_dir.is_dir():
        console.print(f"[red]找不到项目目录: {project_dir}[/red]")
        raise typer.Exit(code=1)

    method_upper = method.upper()
    if method_upper not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
        console.print(f"[red]不支持的方法: {method}[/red]")
        raise typer.Exit(code=1)

    # Django 风格：app 的 api/__init__.py 会自动扫描本目录，无需改任何既有文件
    if app is not None:
        app_path = project_dir / app_dir / app
        if not app_path.is_dir():
            console.print(f"[red]找不到应用目录: {app_path}[/red]")
            console.print(f"  先用 swift-api startapp {app} 生成应用")
            raise typer.Exit(code=1)
        endpoints_dir = app_path / "api"
    else:
        endpoints_dir = project_dir / "endpoints"
    endpoints_dir.mkdir(parents=True, exist_ok=True)

    file_name = re.sub(r"[^a-z0-9_]", "_", name.lower()) + ".py"
    target = endpoints_dir / file_name
    if target.exists():
        console.print(f"[red]已存在: {target}（换个名字或先删除）[/red]")
        raise typer.Exit(code=1)

    full_route = route or f"/{name.replace('_', '-')}"
    if not full_route.startswith("/"):
        full_route = "/" + full_route

    # `--route` 是完整路径；`--prefix` 只是 Router 前缀。
    # 两者都写全时自动去重，避免生成 /orders/orders/{id}/refund。
    if app is not None:
        # app 内路由相对于 /api/v1/<app>，默认不再猜前缀
        normalized_prefix = f"/{prefix.strip('/')}" if prefix.strip("/") else ""
        tag = app
    elif prefix:
        normalized_prefix = "/" + prefix.strip("/")
        tag = name.split("_")[0]
    else:
        parts = full_route.split("/", 2)
        normalized_prefix = f"/{parts[1]}" if len(parts) > 1 and parts[1] else ""
        tag = name.split("_")[0]

    handler_path = full_route
    if normalized_prefix and handler_path.startswith(normalized_prefix):
        handler_path = handler_path[len(normalized_prefix) :]
    route_path = handler_path or "/"
    prefix = normalized_prefix
    model = _camel(name)
    content = _TEMPLATE.format(
        title=name.replace("_", " "),
        prefix=prefix,
        tag=tag,
        path=route_path,
        method=method_upper.lower(),
        status=201 if method_upper == "POST" else 200,
        model=model,
        func=name,
        permission=permission or f"{project}:write",
    )

    if dry_run:
        console.print(content)
        return

    target.write_text(content, encoding="utf-8")
    check = subprocess.run(
        [sys.executable, "-m", "compileall", "-q", str(target)],
        capture_output=True,
        text=True,
    )
    if check.returncode != 0:
        target.unlink(missing_ok=True)
        console.print(f"[red]生成物编译失败：{check.stderr}[/red]")
        raise typer.Exit(code=1)

    mount = f"/api/v1/{app}" if app is not None else ""
    console.print(f"[green]已生成[/green] {target}")
    console.print(
        f"启动后即生效（自动装配）：{mount}{prefix}{route_path}；"
        f"当前返回 501，请实现 {name}()。"
    )
