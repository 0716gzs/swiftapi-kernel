"""`swiftapi admin`：后台账号的创建与维护（不经过 Web，避免"首个账号"死锁）。"""

from __future__ import annotations

import asyncio
import getpass

import typer
from rich.console import Console
from rich.table import Table
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from swiftapi.config.settings import SettingsError, load_settings
from swiftapi.core.admin.accounts import (
    AdminRole,
    AdminStatus,
    AdminUser,
    create_user,
    get_user_by_username,
    prune_login_throttle,
    set_password,
)
from swiftapi.core.db.engine import create_database

admin_app = typer.Typer(help="后台账号：创建 / 列表 / 改密 / 启停", no_args_is_help=True)
console = Console()


def _settings(settings_module: str | None) -> object:
    try:
        return load_settings(settings_module)
    except SettingsError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc


def _password(value: str | None) -> str:
    if value:
        return value
    first = getpass.getpass("口令: ")
    second = getpass.getpass("再输一次: ")
    if first != second:
        console.print("[red]两次输入不一致[/red]")
        raise typer.Exit(code=1)
    return first


async def _run(settings: object, action: str, **kwargs: object) -> None:
    database = create_database(settings)  # type: ignore[arg-type]
    try:
        async with database.session_factory() as session, session.begin():
            if action == "create":
                user = await create_user(
                    session,
                    username=str(kwargs["username"]),
                    password=str(kwargs["password"]),
                    role=AdminRole(str(kwargs["role"])),
                    tenant_slug=kwargs.get("tenant"),  # type: ignore[arg-type]
                )
                console.print(f"[green]已创建[/green] {user.username}（{user.role}）")
            elif action == "list":
                rows = list((await session.execute(select(AdminUser))).scalars())
                table = Table(title="后台账号")
                table.add_column("用户名")
                table.add_column("角色")
                table.add_column("状态")
                table.add_column("租户")
                table.add_column("最近登录")
                for row in rows:
                    table.add_row(
                        row.username,
                        row.role,
                        row.status,
                        row.tenant_slug or "-",
                        row.last_login_at.strftime("%Y-%m-%d %H:%M") if row.last_login_at else "-",
                    )
                console.print(table)
            elif action == "password":
                target = await get_user_by_username(session, str(kwargs["username"]))
                if target is None:
                    console.print("[red]账号不存在[/red]")
                    raise typer.Exit(code=1)
                await set_password(session, target, str(kwargs["password"]))
                console.print(f"[green]已重置[/green] {target.username} 的口令")
            elif action == "prune":
                removed = await prune_login_throttle(
                    session,
                    older_than_s=int(str(kwargs["hours"])) * 3600,
                    dry_run=bool(kwargs["dry_run"]),
                )
                verb = "可清理" if kwargs["dry_run"] else "已清理"
                console.print(f"[green]{verb}[/green] {removed} 条过期节流记录")
            elif action == "status":
                target = await get_user_by_username(session, str(kwargs["username"]))
                if target is None:
                    console.print("[red]账号不存在[/red]")
                    raise typer.Exit(code=1)
                target.status = (
                    AdminStatus.DISABLED.value
                    if kwargs["enable"] is False
                    else AdminStatus.ACTIVE.value
                )
                target.failed_attempts = 0
                target.locked_until = None
                target.session_epoch = int(target.session_epoch or 0) + 1
                await session.flush()
                console.print(f"[green]已更新[/green] {target.username} → {target.status}")
    except OperationalError as exc:
        console.print(f"[red]数据库表不存在[/red]，先执行迁移：swiftapi db upgrade\n{exc}")
        raise typer.Exit(code=1) from exc
    finally:
        await database.aclose()


@admin_app.command("create-user")
def create_user_command(
    username: str = typer.Option(..., "--username", "-u", help="登录名"),
    password: str | None = typer.Option(None, "--password", "-p", help="口令（留空则交互输入）"),
    role: str = typer.Option("admin", "--role", help="admin / admin_operator / admin_viewer"),
    tenant: str | None = typer.Option(None, "--tenant", help="登录后绑定的租户 slug"),
    settings: str | None = typer.Option(None, "--settings", "-s"),
) -> None:
    """创建后台账号（首个管理员用）。"""
    resolved = _settings(settings)
    try:
        AdminRole(role)
    except ValueError:
        console.print(f"[red]未知角色[/red] {role}")
        raise typer.Exit(code=2) from None
    asyncio.run(
        _run(
            resolved,
            "create",
            username=username,
            password=_password(password),
            role=role,
            tenant=tenant,
        )
    )


@admin_app.command("list-users")
def list_users(
    settings: str | None = typer.Option(None, "--settings", "-s"),
) -> None:
    """列出所有后台账号。"""
    asyncio.run(_run(_settings(settings), "list"))


@admin_app.command("set-password")
def set_password_command(
    username: str = typer.Option(..., "--username", "-u"),
    password: str | None = typer.Option(None, "--password", "-p"),
    settings: str | None = typer.Option(None, "--settings", "-s"),
) -> None:
    """重置某个账号的口令（同时清除锁定）。"""
    asyncio.run(
        _run(_settings(settings), "password", username=username, password=_password(password))
    )


@admin_app.command("disable")
def disable_user(
    username: str = typer.Option(..., "--username", "-u"),
    settings: str | None = typer.Option(None, "--settings", "-s"),
) -> None:
    """停用账号（已签发的 Cookie 会在下次请求时被拒）。"""
    asyncio.run(_run(_settings(settings), "status", username=username, enable=False))


@admin_app.command("enable")
def enable_user(
    username: str = typer.Option(..., "--username", "-u"),
    settings: str | None = typer.Option(None, "--settings", "-s"),
) -> None:
    """启用账号并清除失败计数。"""
    asyncio.run(_run(_settings(settings), "status", username=username, enable=True))


__all__ = ["admin_app"]


@admin_app.command("prune-throttle")
def prune_throttle(
    older_than_hours: int = typer.Option(24, "--older-than-hours", help="清理多少小时前的记录"),
    dry_run: bool = typer.Option(False, "--dry-run", help="只统计，不删除"),
    settings: str | None = typer.Option(None, "--settings", "-s"),
) -> None:
    """清理过期的登录节流记录（建议放 cron，每天一次）。"""
    asyncio.run(
        _run(
            _settings(settings),
            "prune",
            hours=older_than_hours,
            dry_run=dry_run,
        )
    )
