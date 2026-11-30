"""`swiftapi openapi`：导出契约与前端类型。"""

from __future__ import annotations

import json
from pathlib import Path

import typer
from rich.console import Console

from swiftapi.config.settings import SettingsError, load_settings
from swiftapi.core.docs.tsgen import generate_typescript

openapi_app = typer.Typer(help="OpenAPI 契约导出", no_args_is_help=True)
console = Console()


@openapi_app.command("spec")
def export_spec(
    out: Path = typer.Option(Path("openapi.json"), "--out"),
    settings: str | None = typer.Option(None, "--settings", "-s"),
) -> None:
    """导出 openapi.json（提交到仓库，PR 可 diff）。"""
    from swiftapi.app.factory import create_app

    try:
        app = create_app(load_settings(settings))
    except SettingsError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    out.write_text(json.dumps(app.openapi(), ensure_ascii=False, indent=2), encoding="utf-8")
    console.print(f"[green]已导出[/green] {out}")


@openapi_app.command("ts")
def export_typescript(
    out: Path = typer.Option(Path("clients/ts/types.ts"), "--out"),
    settings: str | None = typer.Option(None, "--settings", "-s"),
) -> None:
    """生成 TypeScript 类型（前端直接 import）。"""
    from swiftapi.app.factory import create_app

    try:
        app = create_app(load_settings(settings))
    except SettingsError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(generate_typescript(app.openapi()), encoding="utf-8")
    console.print(f"[green]已生成[/green] {out}")
