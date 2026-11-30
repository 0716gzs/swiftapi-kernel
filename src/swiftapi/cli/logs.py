"""`swiftapi logs`：查看与手动触发日志归档。"""

from __future__ import annotations

import typer
from rich.console import Console

from swiftapi.config.settings import Settings, SettingsError, load_settings
from swiftapi.core.observability.archive import LogArchiver

logs_app = typer.Typer(help="日志：归档 / 状态", no_args_is_help=True)
console = Console()


def _settings(module: str | None) -> Settings:
    try:
        return load_settings(module)
    except SettingsError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc


@logs_app.command("archive")
def archive(
    settings: str | None = typer.Option(None, "--settings", "-s", help="settings 模块路径"),
    force: bool = typer.Option(False, "--force", help="忽略周期，立即归档"),
) -> None:
    """把 logs/ 下的日志压成 zip 存到 log_archive_dir，然后删除原文件。"""
    resolved = _settings(settings)
    archiver = LogArchiver(resolved)

    if not force and not archiver.is_due():
        last = archiver.last_archived_at()
        console.print(
            f"[yellow]未到归档周期[/yellow]（每 {resolved.observability.log_archive_interval_days} 天，"
            f"上次：{last.isoformat() if last else '从未'}）；加 --force 立即归档"
        )
        return

    result = archiver.archive()
    if result.empty:
        console.print("没有可归档的日志")
        return
    console.print(
        f"[green]已归档[/green] {result.path}（{len(result.files)} 个文件，{result.bytes_written} 字节）"
    )


@logs_app.command("status")
def status(
    settings: str | None = typer.Option(None, "--settings", "-s"),
) -> None:
    """查看日志目录、归档目录与下次归档判定。"""
    resolved = _settings(settings)
    archiver = LogArchiver(resolved)
    files = archiver.collect()
    console.print(f"log_dir      : {archiver.log_dir}")
    console.print(f"archive_dir  : {archiver.archive_dir}")
    console.print(f"待归档文件   : {len(files)}")
    console.print(f"上次归档     : {archiver.last_archived_at() or '从未'}")
    console.print(f"周期         : {resolved.observability.log_archive_interval_days} 天")
    console.print(f"现在是否到期 : {archiver.is_due()}")
