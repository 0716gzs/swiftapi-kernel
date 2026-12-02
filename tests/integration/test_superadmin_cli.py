"""超级管理员 CLI：交互式创建 / 凭邮箱改密 / 双重校验删除。"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import textwrap
from pathlib import Path

from swiftapi.config.settings import Settings
from swiftapi.core.admin.accounts import AdminUser, authenticate
from swiftapi.core.db.engine import create_database
from swiftapi.db import BaseModel


def _make_project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "core").mkdir(parents=True)
    (root / "__init__.py").write_text("", encoding="utf-8")
    (root / "core" / "__init__.py").write_text("", encoding="utf-8")
    database = tmp_path / "app.db"
    (root / "core" / "settings.py").write_text(
        textwrap.dedent(
            f"""
            settings = {{
                "app": {{"name": "proj", "env": "test"}},
                "database": {{"url": "sqlite+aiosqlite:///{database}"}},
                "observability": {{"log_sql": False, "log_to_file": False}},
            }}
            """
        ),
        encoding="utf-8",
    )
    return root


def _init_db(project: Path) -> None:
    settings = Settings(
        app={"env": "test"},
        database={"url": f"sqlite+aiosqlite:///{project.parent / 'app.db'}"},
        observability={"log_sql": False, "log_to_file": False},
    )

    async def run() -> None:
        database = create_database(settings)
        async with database.engine.begin() as connection:
            await connection.run_sync(BaseModel.metadata.create_all)
        await database.aclose()

    asyncio.run(run())


def _run(project: Path, *args: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "swiftapi.cli.main", *args],
        input=stdin,
        capture_output=True,
        text=True,
        cwd=project,
        env={**os.environ, "PYTHONPATH": str(project.parent)},
        check=False,
    )


def _create(project: Path, stdin: str) -> subprocess.CompletedProcess[str]:
    return _run(project, "createsuperadmin", stdin=stdin)


def _fetch(project: Path, username: str) -> AdminUser | None:
    settings = Settings(
        app={"env": "test"},
        database={"url": f"sqlite+aiosqlite:///{project.parent / 'app.db'}"},
        observability={"log_sql": False, "log_to_file": False},
    )

    async def run() -> AdminUser | None:
        database = create_database(settings)
        try:
            async with database.session_factory() as session:
                from sqlalchemy import select

                return (
                    await session.execute(
                        select(AdminUser).where(AdminUser.username == username)
                    )
                ).scalar_one_or_none()
        finally:
            await database.aclose()

    return asyncio.run(run())


def _auth(project: Path, username: str, password: str) -> str | None:
    settings = Settings(
        app={"env": "test"},
        database={"url": f"sqlite+aiosqlite:///{project.parent / 'app.db'}"},
        observability={"log_sql": False, "log_to_file": False},
    )

    async def run() -> str | None:
        database = create_database(settings)
        try:
            async with database.session_factory() as session:
                return (await authenticate(session, username, password)).error
        finally:
            await database.aclose()

    return asyncio.run(run())


def test_createsuperadmin_creates_account(tmp_path: Path) -> None:
    project = _make_project(tmp_path)
    _init_db(project)

    result = _create(project, "admin\nadmin12345\nadmin@example.com\n")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "已创建超级管理员" in result.stdout
    user = _fetch(project, "admin")
    assert user is not None
    assert user.email == "admin@example.com"
    assert user.role == "admin"
    assert _auth(project, "admin", "admin12345") is None


def test_createsuperadmin_reprompts_on_duplicate_username_and_email(tmp_path: Path) -> None:
    project = _make_project(tmp_path)
    _init_db(project)
    assert _create(project, "admin\nadmin12345\nadmin@example.com\n").returncode == 0

    # 第一次用户名重复、第一次邮箱重复，都应重新提问
    result = _create(
        project,
        "admin\neditor\neditor12345\nadmin@example.com\neditor@example.com\n",
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "用户名已存在" in result.stdout
    assert "邮箱已被绑定" in result.stdout
    assert _fetch(project, "editor") is not None


def test_retrieve_pwd_updates_password(tmp_path: Path) -> None:
    project = _make_project(tmp_path)
    _init_db(project)
    assert _create(project, "admin\nadmin12345\nadmin@example.com\n").returncode == 0

    result = _run(
        project,
        "retrieve_pwd",
        "admin@example.com",
        stdin="newpass12345\nnewpass12345\n",
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "邮箱校验通过" in result.stdout
    assert "口令已更新" in result.stdout
    assert _auth(project, "admin", "newpass12345") is None
    assert _auth(project, "admin", "admin12345") == "invalid"


def test_retrieve_pwd_unknown_email(tmp_path: Path) -> None:
    project = _make_project(tmp_path)
    _init_db(project)

    result = _run(project, "retrieve_pwd", "nobody@example.com", stdin="")

    assert result.returncode == 1
    assert "邮箱未绑定任何后台账号" in result.stdout


def test_retrieve_pwd_retries_on_mismatch(tmp_path: Path) -> None:
    project = _make_project(tmp_path)
    _init_db(project)
    assert _create(project, "admin\nadmin12345\nadmin@example.com\n").returncode == 0

    result = _run(
        project,
        "retrieve_pwd",
        "admin@example.com",
        stdin="newpass12345\nnewpass99999\nnewpass12345\nnewpass12345\n",
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "两次输入不一致" in result.stdout
    assert _auth(project, "admin", "newpass12345") is None


def test_deletesuperadmin_requires_both_fields(tmp_path: Path) -> None:
    project = _make_project(tmp_path)
    _init_db(project)
    assert _create(project, "admin\nadmin12345\nadmin@example.com\n").returncode == 0

    result = _run(
        project,
        "deletesuperadmin",
        stdin="admin\nother@example.com\nyes\n",
    )

    assert result.returncode == 1
    assert "用户名与邮箱不匹配" in result.stdout
    assert _fetch(project, "admin") is not None


def test_deletesuperadmin_no_cancels(tmp_path: Path) -> None:
    project = _make_project(tmp_path)
    _init_db(project)
    assert _create(project, "admin\nadmin12345\nadmin@example.com\n").returncode == 0

    result = _run(project, "deletesuperadmin", stdin="admin\nadmin@example.com\nno\n")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "已取消" in result.stdout
    assert _fetch(project, "admin") is not None


def test_deletesuperadmin_yes_deletes(tmp_path: Path) -> None:
    project = _make_project(tmp_path)
    _init_db(project)
    assert _create(project, "admin\nadmin12345\nadmin@example.com\n").returncode == 0

    result = _run(project, "deletesuperadmin", stdin="admin\nadmin@example.com\nyes\n")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "删除后的数据无法恢复" in result.stdout
    assert "已删除" in result.stdout
    assert _fetch(project, "admin") is None
