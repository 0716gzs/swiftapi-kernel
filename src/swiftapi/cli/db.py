"""`swiftapi db`：生成迁移、执行迁移、查看历史。

迁移文件只存"目标结构快照"，执行时按当前库 diff 生成 DDL——
同一份迁移因此能在 PG / MySQL / SQLite 上跑。
"""

from __future__ import annotations

import asyncio
import importlib
import re
from pathlib import Path

import typer
from pydantic import SecretStr
from rich.console import Console
from sqlalchemy import text

from swiftapi.config.settings import Settings, SettingsError, load_settings
from swiftapi.core.db.dialects import get_adapter
from swiftapi.core.db.engine import Database, create_database
from swiftapi.core.db.migrate.render import load_chain, write_revision
from swiftapi.core.db.migrate.runner import MigrationRunner, describe
from swiftapi.core.db.migrate.schema import introspect
from swiftapi.db import BaseModel

db_app = typer.Typer(help="数据库迁移（model → 迁移文件 → 执行）", no_args_is_help=True)
console = Console()


def _settings(settings_module: str | None) -> Settings:
    try:
        return load_settings(settings_module)
    except SettingsError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc


def _database(settings: Settings) -> Database:
    return create_database(settings)


def _database_at(settings: Settings, *, url: str | None = None, connect_args: dict[str, object] | None = None) -> Database:
    return create_database(settings, url=url, connect_args=connect_args)


def _settings_with_url(settings: Settings, url: str) -> Settings:
    database = settings.database.model_copy(update={"url": SecretStr(url)})
    return settings.model_copy(update={"database": database})


def _announce(resolved: object) -> None:
    """每次 db 命令都先说清楚：读的哪个配置、连的哪个库。"""
    from swiftapi.config.settings import active_settings_source, describe_database

    source = active_settings_source()
    module = source.get("module") or "内核默认值"
    how = "（自动发现）" if source.get("discovered") else ""
    console.print(
        f"[dim]配置: {module}{how} → {describe_database(resolved)}[/dim]"  # type: ignore[arg-type]
    )


def _import_models(modules: list[str]) -> None:
    for module in modules:
        try:
            importlib.import_module(module)
        except ImportError as exc:
            console.print(f"[red]无法导入模型模块 {module!r}: {exc}[/red]")
            raise typer.Exit(code=1) from exc


@db_app.command("revision")
def revision(
    message: str = typer.Option(..., "-m", "--message", help="迁移说明"),
    models: list[str] = typer.Option(
        ..., "--models", help="模型模块（可多次指定，如 myproject.models）"
    ),
    directory: Path = typer.Option(Path("migrations"), "--dir", help="迁移文件目录"),
    settings: str | None = typer.Option(None, "--settings", "-s"),
) -> None:
    """按当前模型生成一份迁移文件（不执行）。"""
    resolved = _settings(settings)
    _announce(resolved)
    _import_models(models)
    # 内核自带表（outbox / processed_event / admin_audit）必须一起进迁移
    import swiftapi.core.framework_models  # noqa: F401

    adapter = get_adapter(resolved.database.dialect)
    snapshot = introspect(BaseModel.metadata, adapter)
    chain = load_chain(directory)
    previous = chain[-1].revision if chain else None
    path = write_revision(directory, message=message, previous=previous, target=snapshot)
    console.print(f"[green]已生成[/green] {path}（{len(snapshot.tables)} 张表）")


@db_app.command("upgrade")
def upgrade(
    directory: Path = typer.Option(Path("migrations"), "--dir"),
    settings: str | None = typer.Option(None, "--settings", "-s"),
    dry_run: bool = typer.Option(False, "--dry-run", help="只打印 DDL，不执行"),
    allow_destructive: bool = typer.Option(False, "--allow-destructive"),
    database_url: str | None = typer.Option(
        None, "--database-url", help="租户独立库：在该库执行迁移（database 级租户）"
    ),
    tenant_schema: str | None = typer.Option(
        None, "--tenant-schema", help="租户 schema：在 PostgreSQL schema 内执行迁移"
    ),
) -> None:
    """执行尚未应用的迁移。

    `--database-url` / `--tenant-schema` 用于物理隔离租户的库/schema 初始化；
    与 `tenant.database_url_template` / `schema_prefix` 对应。
    """
    if database_url is not None and tenant_schema is not None:
        console.print("[red]--database-url 与 --tenant-schema 不能同时使用[/red]")
        raise typer.Exit(code=1)

    resolved = _settings(settings)
    if tenant_schema is not None and resolved.database.dialect != "postgresql":
        console.print("[red]--tenant-schema 只支持 PostgreSQL[/red]")
        raise typer.Exit(code=1)
    if tenant_schema is not None and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", tenant_schema):
        console.print("[red]--tenant-schema 必须是合法 SQL 标识符（字母/数字/下划线）[/red]")
        raise typer.Exit(code=1)
    if database_url is not None:
        resolved = _settings_with_url(resolved, database_url)

    _announce(resolved)
    chain = load_chain(directory)
    if not chain:
        console.print(f"[yellow]没有迁移文件[/yellow]（目录：{directory}）")
        console.print("先用 `swiftapi db revision --models <模块>` 生成")
        return

    async def _run() -> int:
        database = _database(resolved)
        if tenant_schema is not None:
            adapter = get_adapter(resolved.database.dialect)
            async with database.engine.begin() as connection:
                await connection.execute(
                    text(f"CREATE SCHEMA IF NOT EXISTS {adapter.quote(tenant_schema)}")
                )
            await database.aclose()
            database = _database_at(
                resolved,
                connect_args={"server_settings": {"search_path": f'"{tenant_schema}",public'}},
            )
        try:
            runner = MigrationRunner(database, get_adapter(resolved.database.dialect))
            statements = await runner.upgrade(
                chain, allow_destructive=allow_destructive, dry_run=dry_run
            )
            if statements:
                console.print(describe(statements))
            return len(statements)
        finally:
            await database.aclose()

    try:
        count = asyncio.run(_run())
    except Exception as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    console.print(f"[green]{'预演' if dry_run else '已执行'}[/green] {count} 条语句")


@db_app.command("history")
def history(
    settings: str | None = typer.Option(None, "--settings", "-s"),
) -> None:
    """查看已应用的迁移。"""
    resolved = _settings(settings)

    async def _run() -> list[tuple[str, str, str]]:
        database = _database(resolved)
        try:
            runner = MigrationRunner(database, get_adapter(resolved.database.dialect))
            await runner.ensure_history()
            return [(item.revision, item.checksum, item.applied_at) for item in await runner.applied()]
        finally:
            await database.aclose()

    for revision_id, checksum, applied_at in asyncio.run(_run()):
        console.print(f"{revision_id}  {checksum}  {applied_at}")
