"""`swiftapi` 命令行：配置查看、启动自检、本地启动。

CLI 只做"人要看的事"，不承担任何业务逻辑，也不连接数据库。
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys

import typer
from rich.console import Console
from rich.table import Table

from swiftapi.cli.admin import admin_app
from swiftapi.cli.appref import discover_app_reference, import_factory
from swiftapi.cli.audit import audit_app
from swiftapi.cli.db import db_app
from swiftapi.cli.entrypoint import (
    entrypoint_hint,
    entrypoint_status,
    warn_if_entrypoint_missing,
)
from swiftapi.cli.logs import logs_app
from swiftapi.cli.new import new_app
from swiftapi.cli.openapi import openapi_app
from swiftapi.cli.scaffold import scaffold_app
from swiftapi.cli.superadmin import createsuperadmin, deletesuperadmin, retrieve_pwd
from swiftapi.config.settings import (
    Settings,
    SettingsError,
    discover_settings_module,
    load_settings,
)
from swiftapi.version import __version__

app = typer.Typer(
    name="swiftapi",
    help="SwiftAPI 工程内核 CLI",
    no_args_is_help=True,
    add_completion=False,
)
config_app = typer.Typer(help="配置：查看生效值（已脱敏）", no_args_is_help=True)
app.add_typer(config_app, name="config")
app.add_typer(db_app, name="db")
app.add_typer(openapi_app, name="openapi")
app.add_typer(new_app, name="new")
app.add_typer(scaffold_app)
app.add_typer(logs_app, name="logs")
app.add_typer(audit_app, name="audit")
app.add_typer(admin_app, name="admin")
app.command("createsuperadmin")(createsuperadmin)
app.command("retrieve_pwd")(retrieve_pwd)
app.command("deletesuperadmin")(deletesuperadmin)

console = Console()

# 与 Django 的 manage.py 一致：CLI 以"当前目录"为项目根
if os.getcwd() not in sys.path:
    sys.path.insert(0, os.getcwd())


def _load_or_exit(settings_module: str | None = None) -> Settings:
    try:
        return load_settings(settings_module)
    except SettingsError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc


@app.command()
def version() -> None:
    """打印版本号。"""
    console.print(f"swiftapi {__version__}")


@config_app.command("show")
def config_show(
    settings: str | None = typer.Option(None, "--settings", "-s", help="settings 模块路径"),
    as_json: bool = typer.Option(False, "--json", help="输出机器可读 JSON（含来源）"),
) -> None:
    """打印生效配置摘要（密钥只显示指纹）+ 配置来源。"""
    from swiftapi.config.settings import active_settings_source

    settings_obj = _load_or_exit(settings)
    source = active_settings_source()
    summary = settings_obj.redacted_summary()

    if as_json:
        console.print_json(json.dumps({"source": source, "settings": summary}, ensure_ascii=False, default=str))
        return

    table = Table(title="配置来源")
    table.add_column("项")
    table.add_column("值")
    table.add_row("settings 模块", str(source.get("module") or "内核默认值"))
    mode = "自动发现" if source.get("discovered") else ("环境变量" if source.get("from_env") else "显式/默认")
    table.add_row("发现方式", mode)
    table.add_row("工作目录", str(source.get("cwd") or "-"))
    table.add_row("数据库", str(source.get("database") or "-"))
    console.print(table)
    console.print_json(json.dumps(summary, ensure_ascii=False, default=str))


@app.command()
def check(
    settings: str | None = typer.Option(None, "--settings", "-s", help="settings 模块路径"),
) -> None:
    """启动自检：配置校验 + 依赖图校验（不连接任何外部服务）。"""
    from swiftapi.app.factory import build_container
    from swiftapi.core.db.engine import create_database

    settings_obj = _load_or_exit(settings)
    database = create_database(settings_obj)
    container = build_container(settings_obj, database)

    table = Table(title="启动自检")
    table.add_column("检查项")
    table.add_column("结果")

    table.add_row("配置加载", "[green]OK[/green]")
    failed = False
    try:
        container.seal()
        table.add_row("依赖图", f"[green]OK[/green]（{len(container.keys)} 个 provider）")
    except Exception as exc:
        table.add_row("依赖图", f"[red]FAIL[/red] {exc}")
        failed = True

    table.add_row("数据库方言", settings_obj.database.dialect)
    table.add_row("多租户", "开启" if settings_obj.tenant.enabled else "关闭")
    try:
        _check_project_app(settings_obj, table)
    except Exception as exc:
        table.add_row("项目应用", f"[red]FAIL[/red] {exc}")
        failed = True

    _check_entrypoint(table)

    console.print(table)
    hint = entrypoint_hint()
    if hint is not None:
        # 提示里有 `[swiftapi]` 这类方括号文本，关掉 rich 的 markup 解析，原样输出
        console.print(hint, markup=False)
    import asyncio

    asyncio.run(database.aclose())
    if failed:
        raise typer.Exit(code=1)


def _check_entrypoint(table: Table) -> None:
    """命令行入口：脚本没在 PATH 上时只提示，不算自检失败。"""
    status = entrypoint_status()
    if status.ok:
        table.add_row("CLI 入口", f"[green]OK[/green]（{status.on_path}）")
        return
    where = "、".join(str(directory) for directory in status.orphans) or "未安装为命令"
    table.add_row("CLI 入口", f"[yellow]WARN[/yellow] 不在 PATH 上（{where}）")


def _check_project_app(settings_obj: object, table: Table) -> None:
    """构建项目应用并生成一次 OpenAPI：路由 import 错误在 check 阶段暴露。"""
    from swiftapi.cli.appref import (
        KERNEL_APP,
        call_factory,
        discover_app_reference,
        import_factory,
    )

    reference = discover_app_reference()
    if reference == KERNEL_APP:
        table.add_row("项目应用", "[dim]未发现（使用内核默认应用）[/dim]")
        return
    app = call_factory(import_factory(reference), settings_obj)
    paths = app.openapi()["paths"]
    table.add_row("项目应用", f"[green]OK[/green]（{reference}，{len(paths)} 个路径）")


def _port_owner(port: int) -> str:
    """尽量查出端口占用者（macOS/Linux 的 lsof；查不到就空串）。"""
    try:
        output = subprocess.run(
            ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-F", "pcn"],
            capture_output=True,
            text=True,
            timeout=2,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    pid = command = ""
    for line in output.splitlines():
        if line.startswith("p"):
            pid = line[1:]
        elif line.startswith("c"):
            command = line[1:]
    if pid and command:
        return f"PID {pid}（{command}）"
    return ""


def _assert_port_free(host: str, port: int) -> None:
    """启动前检查端口：uvicorn 的报错发生在 lifespan 之后，容易误读成"启动又崩了"。"""
    # 用 connect 探测而不是 bind：SO_REUSEADDR 会让 bind 在 macOS 上"假成功"
    target = "127.0.0.1" if host in {"0.0.0.0", "::", ""} else host  # nosec B104 - 仅比较，不绑定
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.3)
        occupied = probe.connect_ex((target, port)) == 0
    if occupied:
        owner = _port_owner(port)
        hint = f"，占用者：{owner}" if owner else ""
        console.print(
            f"[red]端口 {port} 已被占用[/red]{hint}\n"
            f"  → 换端口：swiftapi run --port {port + 1}\n"
            f"  → 或停止占用进程：lsof -tiTCP:{port} -sTCP:LISTEN | xargs kill"
        )
        raise typer.Exit(code=1)


@app.command()
def run(
    host: str = typer.Option("127.0.0.1", help="监听地址（公网部署显式传 0.0.0.0）"),
    port: int = typer.Option(8000, help="监听端口"),
    reload: bool = typer.Option(False, help="开发模式自动重载"),
    app_ref: str | None = typer.Option(
        None, "--app", help="应用工厂，如 mall.app:create_app（默认自动发现项目）"
    ),
) -> None:
    """本地启动服务（生产请用 uvicorn/gunicorn 直接托管）。"""
    import uvicorn

    _assert_port_free(host, port)
    reference = discover_app_reference(app_ref)
    found = discover_settings_module()
    # reload 会另起子进程：用 app_dir 保证子进程也能导入项目包
    app_dir = str(found[1].parent) if found is not None else None

    if reload:
        uvicorn.run(
            reference,
            factory=True,
            host=host,
            port=port,
            reload=True,
            app_dir=app_dir,
        )
    else:
        uvicorn.run(import_factory(reference)(), host=host, port=port)


def main() -> None:  # pragma: no cover - 进程入口
    warn_if_entrypoint_missing()
    try:
        app()
    except SettingsError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1) from exc


if __name__ == "__main__":  # pragma: no cover
    main()
