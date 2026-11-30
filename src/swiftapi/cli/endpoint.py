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
    dry_run: bool = typer.Option(False, "--dry-run", help="只打印，不写文件"),
) -> None:
    """在 <project>/endpoints/ 下生成一个自包含端点文件。"""
    project_dir = Path(path) / project
    endpoints_dir = project_dir / "endpoints"
    if not project_dir.is_dir():
        console.print(f"[red]找不到项目目录: {project_dir}[/red]")
        raise typer.Exit(code=1)
    endpoints_dir.mkdir(exist_ok=True)

    method_upper = method.upper()
    if method_upper not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
        console.print(f"[red]不支持的方法: {method}[/red]")
        raise typer.Exit(code=1)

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
    if prefix:
        normalized_prefix = "/" + prefix.strip("/")
        handler_path = (
            full_route[len(normalized_prefix) :]
            if full_route.startswith(normalized_prefix)
            else full_route
        )
    else:
        parts = full_route.split("/", 2)
        normalized_prefix = f"/{parts[1]}" if len(parts) > 1 and parts[1] else ""
        handler_path = full_route[len(normalized_prefix) :]
    route_path = handler_path or "/"
    prefix = normalized_prefix
    model = _camel(name)
    content = _TEMPLATE.format(
        title=name.replace("_", " "),
        prefix=prefix,
        tag=name.split("_")[0],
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

    console.print(f"[green]已生成[/green] {target}")
    console.print(
        f"启动后即生效（自动装配）：uvicorn --factory {project}.app:create_app。"
        f"当前返回 501，请实现 {name}()。"
    )
