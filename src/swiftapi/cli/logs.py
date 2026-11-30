"""`swiftapi logs`：查看与手动触发日志归档。"""

from __future__ import annotations

import typer
from rich.console import Console

from swiftapi.config.settings import Settings, SettingsError, load_settings
from swiftapi.core.observability.archive import LogArchiver
from swiftapi.core.observability.volume import estimate_volume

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


@logs_app.command("estimate")
def estimate(
    qps: float = typer.Option(1000, "--qps", help="峰值 QPS"),
    ratio: float | None = typer.Option(None, "--ratio", help="采样比例，默认取配置"),
    avg_bytes: int = typer.Option(400, "--avg-bytes", help="单条日志估算字节"),
    replicas: int | None = typer.Option(None, "--replicas", help="副本数，默认取配置"),
    settings: str | None = typer.Option(None, "--settings", "-s"),
) -> None:
    """估算请求体日志的写入量，以及是否会撞到每分钟预算。"""
    resolved = _settings(settings)
    obs = resolved.observability
    used_ratio = obs.log_request_body_sample_ratio if ratio is None else ratio
    volume = estimate_volume(
        qps=qps,
        ratio=used_ratio,
        avg_bytes=avg_bytes,
        max_per_minute=obs.log_request_body_max_per_minute,
        replicas=obs.log_request_body_replicas if replicas is None else replicas,
    )

    console.print(f"峰值 QPS      : {volume.qps}")
    console.print(f"采样比例      : {volume.ratio:.2%}")
    console.print(f"理论条/秒     : {volume.sampled_per_second}")
    console.print(f"副本数        : {volume.replicas}")
    console.print(f"预算条/秒     : {volume.budget_per_second or '不限'}（集群）")
    console.print(f"每副本条/秒   : {volume.per_replica_budget or '不限'}")
    console.print(f"实际条/秒     : {volume.effective_per_second}")
    console.print(f"实际条/天     : {volume.effective_per_day:,}")
    console.print(f"估算体积/天   : {volume.bytes_per_day / 1024 / 1024:.1f} MB")

    if volume.budget_limited:
        console.print(
            "[yellow]注意：理论采样量超过每分钟预算，实际会按预算截断；"
            "要么调大 log_request_body_max_per_minute，要么降低采样比例。[/yellow]"
        )
