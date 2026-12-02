"""超级管理员：交互式创建 / 找回口令 / 删除（不经过 Web，避免"首个账号"死锁）。

三个命令都要求用户名 + 邮箱双重定位，邮箱在库中唯一；删除必须人工输入 yes 确认。
"""

from __future__ import annotations

import asyncio

import typer
from rich.console import Console
from sqlalchemy.exc import OperationalError

from swiftapi.config.settings import Settings, SettingsError, load_settings
from swiftapi.core.admin.accounts import (
    AdminRole,
    create_user,
    get_user_by_email,
    get_user_by_username,
    normalize_email,
    set_password,
    validate_password,
)
from swiftapi.core.db.engine import create_database

console = Console()

_PASSWORD_ATTEMPTS = 3


def _settings(settings_module: str | None) -> Settings:
    try:
        resolved = load_settings(settings_module)
    except SettingsError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    # 交互式命令不需要 SQL 噪音：关掉语句日志（落盘日志也一并关掉）
    return resolved.model_copy(
        update={
            "observability": resolved.observability.model_copy(
                update={"log_sql": False, "log_to_file": False}
            )
        }
    )


def _ask(text: str) -> str:
    return str(typer.prompt(text)).strip()


def _ask_password(text: str) -> str:
    return str(typer.prompt(text, hide_input=True))


def _password_with_policy() -> str:
    while True:
        value = _ask_password("请输入密码")
        problem = validate_password(value)
        if problem is None:
            return value
        console.print(f"[red]{problem}[/red]，请重新输入")


def _database_error(exc: OperationalError) -> typer.Exit:
    console.print(f"[red]数据库表不存在[/red]，先执行迁移：swiftapi db upgrade\n{exc}")
    return typer.Exit(code=1)


async def _create(settings: Settings) -> None:
    database = create_database(settings)
    try:
        async with database.session_factory() as session, session.begin():
            while True:
                username = _ask("请输入用户名")
                if not username:
                    console.print("[red]用户名不能为空[/red]")
                    continue
                if await get_user_by_username(session, username) is not None:
                    console.print(f"[red]用户名已存在[/red] {username}，请重新输入")
                    continue
                break

            password = _password_with_policy()

            while True:
                email = _ask("请输入绑定邮箱")
                if not email:
                    console.print("[red]邮箱不能为空[/red]")
                    continue
                if await get_user_by_email(session, email) is not None:
                    console.print(
                        f"[red]邮箱已被绑定[/red] {normalize_email(email)}，请重新输入"
                    )
                    continue
                break

            user = await create_user(
                session,
                username=username,
                password=password,
                email=email,
                role=AdminRole.ADMIN,
            )
            console.print(f"[green]已创建超级管理员[/green] {user.username}（{user.email}）")
    except OperationalError as exc:
        raise _database_error(exc) from exc
    finally:
        await database.aclose()


async def _retrieve(settings: Settings, email: str) -> None:
    database = create_database(settings)
    try:
        async with database.session_factory() as session, session.begin():
            user = await get_user_by_email(session, email)
            if user is None:
                console.print(f"[red]邮箱未绑定任何后台账号[/red]：{normalize_email(email)}")
                raise typer.Exit(code=1)
            console.print(f"[green]邮箱校验通过[/green]：{user.username}")

            for _ in range(_PASSWORD_ATTEMPTS):
                new_password = _ask_password("请输入新密码")
                confirm = _ask_password("请确认新密码")
                if new_password != confirm:
                    console.print("[red]两次输入不一致[/red]，请重新输入")
                    continue
                problem = validate_password(new_password)
                if problem is not None:
                    console.print(f"[red]{problem}[/red]，请重新输入")
                    continue
                await set_password(session, user, new_password)
                console.print(f"[green]口令已更新[/green]：{user.username}")
                return

            console.print("[red]多次输入不正确，已取消[/red]")
            raise typer.Exit(code=1)
    except OperationalError as exc:
        raise _database_error(exc) from exc
    finally:
        await database.aclose()


async def _delete(settings: Settings) -> None:
    database = create_database(settings)
    try:
        async with database.session_factory() as session, session.begin():
            username = _ask("请输入删除的用户名")
            email = _ask("请输入删除的邮箱")

            user = await get_user_by_username(session, username)
            if user is None or normalize_email(user.email or "") != normalize_email(email):
                console.print("[red]用户名与邮箱不匹配[/red]，未删除任何数据")
                raise typer.Exit(code=1)

            console.print(
                f"[yellow]即将删除[/yellow] {user.username}（{user.email}）\n"
                "[yellow]删除后的数据无法恢复，请慎重考虑后进行删除[/yellow]"
            )
            answer = ""
            while answer not in {"yes", "no"}:
                answer = _ask("输入 yes 删除 / no 取消").lower()
            if answer == "no":
                console.print("[green]已取消[/green]，未删除任何数据")
                return

            await session.delete(user)
            console.print(f"[green]已删除[/green] {user.username}（{user.email}）")
    except OperationalError as exc:
        raise _database_error(exc) from exc
    finally:
        await database.aclose()


def createsuperadmin(
    settings: str | None = typer.Option(None, "--settings", "-s", help="settings 模块路径"),
) -> None:
    """交互式创建超级管理员：用户名 / 邮箱均不可重复。"""
    asyncio.run(_create(_settings(settings)))


def retrieve_pwd(
    email: str = typer.Argument(..., help="账号绑定邮箱"),
    settings: str | None = typer.Option(None, "--settings", "-s", help="settings 模块路径"),
) -> None:
    """凭邮箱重置口令：邮箱校验通过后输入两次新密码。"""
    asyncio.run(_retrieve(_settings(settings), email))


def deletesuperadmin(
    settings: str | None = typer.Option(None, "--settings", "-s", help="settings 模块路径"),
) -> None:
    """删除超级管理员：用户名 + 邮箱都匹配，并输入 yes 确认。"""
    asyncio.run(_delete(_settings(settings)))


__all__ = ["createsuperadmin", "deletesuperadmin", "retrieve_pwd"]
