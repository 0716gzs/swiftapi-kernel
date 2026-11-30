"""`swiftapi audit verify`：校验后台审计哈希链是否完整。"""

from __future__ import annotations

import asyncio

import typer
from rich.console import Console

from swiftapi.config.settings import Settings, SettingsError, load_settings
from swiftapi.core.admin.audit import verify_chain
from swiftapi.core.db.engine import create_database

audit_app = typer.Typer(help="审计日志", no_args_is_help=True)
console = Console()


@audit_app.command("verify")
def verify(
    settings: str | None = typer.Option(None, "--settings", "-s", help="settings 模块路径"),
) -> None:
    """逐行重算哈希链；被篡改或被删除都能定位到具体记录。"""
    try:
        resolved: Settings = load_settings(settings)
    except SettingsError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc

    async def run() -> int:
        database = create_database(resolved)
        try:
            async with database.session_factory() as session:
                result = await verify_chain(session)
        finally:
            await database.aclose()

        if result.ok:
            console.print(f"[green]审计链完整[/green]（{result.checked} 条）")
            return 0
        console.print(
            f"[red]审计链断裂[/red]：第 {result.checked} 条（{result.broken_at}）—— {result.reason}"
        )
        return 1

    raise typer.Exit(code=asyncio.run(run()))
