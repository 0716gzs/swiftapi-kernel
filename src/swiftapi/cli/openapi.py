"""`swiftapi openapi`：导出契约与前端类型。

导出的必须是**项目自己的应用**，不是内核默认应用：
`swiftapi openapi spec` 在项目根目录执行时自动发现 `<包名>.app:create_app`，
也可以用 `--app mall.app:create_app` 显式指定。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import typer
from rich.console import Console

from swiftapi.cli.appref import call_factory, discover_app_reference, import_factory
from swiftapi.config.settings import SettingsError, load_settings
from swiftapi.core.docs.tsgen import generate_typescript

openapi_app = typer.Typer(help="OpenAPI 契约导出", no_args_is_help=True)
console = Console()

def _resolve_app(app_ref: str | None, settings_module: str | None) -> Any:
    """按 `--app` / 自动发现构建应用；都没找到才回落到内核默认应用。"""
    settings = load_settings(settings_module)
    reference = discover_app_reference(app_ref)
    return call_factory(import_factory(reference), settings)


def _build_app(app_ref: str | None, settings_module: str | None) -> Any:
    try:
        return _resolve_app(app_ref, settings_module)
    except SettingsError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    except (ImportError, AttributeError) as exc:
        console.print(f"[red]无法加载应用工厂：{exc}[/red]")
        console.print("用 --app <模块>:<工厂> 指定，例如 --app mall.app:create_app")
        raise typer.Exit(code=1) from exc


@openapi_app.command("spec")
def export_spec(
    out: Path = typer.Option(Path("openapi.json"), "--out"),
    settings: str | None = typer.Option(None, "--settings", "-s"),
    app: str | None = typer.Option(
        None, "--app", help="应用工厂，如 mall.app:create_app（默认自动发现）"
    ),
) -> None:
    """导出 openapi.json（提交到仓库，PR 可 diff）。"""
    resolved = _build_app(app, settings)
    out.write_text(json.dumps(resolved.openapi(), ensure_ascii=False, indent=2), encoding="utf-8")
    console.print(f"[green]已导出[/green] {out}")


@openapi_app.command("ts")
def export_typescript(
    out: Path = typer.Option(Path("clients/ts/types.ts"), "--out"),
    settings: str | None = typer.Option(None, "--settings", "-s"),
    app: str | None = typer.Option(
        None, "--app", help="应用工厂，如 mall.app:create_app（默认自动发现）"
    ),
) -> None:
    """生成 TypeScript 类型（前端直接 import）。"""
    resolved = _build_app(app, settings)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(generate_typescript(resolved.openapi()), encoding="utf-8")
    console.print(f"[green]已生成[/green] {out}")
