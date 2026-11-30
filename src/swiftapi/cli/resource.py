"""`swiftapi new resource`：生成一条完整的 CRUD 竖切（含可运行测试）。

为什么不是一个"骨架 + TODO"：生成器只保证结构正确时，用户仍要手写
service/测试，第一小时体验断在"骨架能跑但业务是空"这一步。
这里直接生成**可运行、可测试**的最小业务：建/查/改/删 + 事件 + 测试。
"""

from __future__ import annotations

import re
import string
import subprocess
import sys
from pathlib import Path

import typer
from rich.console import Console

resource_app = typer.Typer(help="生成 CRUD 资源（model/schema/service/router/test）", no_args_is_help=True)
console = Console()


def _render_variant(content: str, *, idempotency: bool) -> str:
    """保留所需分支，丢弃另一分支与所有标记行。"""
    drop = "plain" if idempotency else "idempotency"
    content = re.sub(rf"[ \t]*# <{drop}>.*?# </{drop}>\n", "", content, flags=re.S)
    return re.sub(r"[ \t]*# </?(idempotency|plain)>[^\n]*\n", "", content)


def _camel(name: str) -> str:
    return "".join(part.capitalize() for part in re.split(r"[_\-\s]+", name) if part)


MODEL = '''"""${title} 模型（由 swiftapi new resource 生成）。"""

from __future__ import annotations

import uuid
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Mapped, mapped_column

from swiftapi.db import (
    LongText,
    ShortText,
    SoftDeleteMixin,
    TenantScopedModel,
    TimestampMixin,
    UUIDType,
    VersionMixin,
)


class ${model}(TenantScopedModel, TimestampMixin, SoftDeleteMixin, VersionMixin):
    __tablename__ = "${table}"
    __module_schema__ = "${project}"

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(ShortText(120), index=True)
    note: Mapped[str | None] = mapped_column(LongText(), nullable=True)

    def __repr__(self) -> str:
        return f"<${model} {self.id} {self.name}>"
'''

SCHEMAS = '''"""${title} 契约。"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import StringConstraints

from swiftapi.core.validation.base import OutModel, StrictModel

Name = Annotated[str, StringConstraints(min_length=1, max_length=120)]
Note = Annotated[str, StringConstraints(max_length=2000)]


class ${model}Create(StrictModel):
    name: Name
    note: Note | None = None


class ${model}Update(StrictModel):
    name: Name | None = None
    note: Note | None = None


class ${model}Out(OutModel):
    id: UUID
    name: str
    note: str | None
    version: int
    created_at: datetime
'''

SERVICE = '''"""${title} 用例：事务边界 + 事件。"""

from __future__ import annotations

from uuid import UUID

from swiftapi.core.db.unit_of_work import UnitOfWork
from swiftapi.core.errors.base import NotFound
from swiftapi.core.messaging.outbox import emit
from swiftapi.db import CRUDBase
from ${project}.resources.${name}.model import ${model}
from ${project}.resources.${name}.schemas import ${model}Create, ${model}Update

CREATED = "${project}.${name}.created"
UPDATED = "${project}.${name}.updated"
DELETED = "${project}.${name}.deleted"

${model}CRUD = CRUDBase(${model})


class ${model}Service:
    def __init__(self, uow: UnitOfWork) -> None:
        self.uow = uow
        self.crud = ${model}CRUD

    async def create(self, payload: ${model}Create, *, tenant_id: UUID) -> ${model}:
        async with self.uow:
            return await self.create_in_session(self.uow.session, payload, tenant_id=tenant_id)

    async def create_in_session(self, session, payload: ${model}Create, *, tenant_id: UUID) -> ${model}:
        """与幂等记录同事务写入（外部不要 commit）。"""
        row = await self.crud.create(session, payload.model_dump(), tenant_id=tenant_id)
        await emit(session, CREATED, {"id": str(row.id)}, tenant_id=tenant_id)
        return row

    async def list(
        self, *, tenant_id: UUID, limit: int = 20, offset: int = 0
    ) -> tuple[list[${model}], int]:
        async with self.uow:
            return await self.crud.list(
                self.uow.session, tenant_id=tenant_id, order_by="-created_at",
                limit=limit, offset=offset,
            )

    async def get(self, row_id: UUID, *, tenant_id: UUID) -> ${model}:
        async with self.uow:
            row = await self.crud.get(self.uow.session, row_id, tenant_id=tenant_id)
        if row is None:
            raise NotFound(f"${model} {row_id} 不存在")
        return row

    async def update(self, row_id: UUID, payload: ${model}Update, *, tenant_id: UUID) -> ${model}:
        async with self.uow:
            row = await self.crud.get(self.uow.session, row_id, tenant_id=tenant_id)
            if row is None:
                raise NotFound(f"${model} {row_id} 不存在")
            await self.crud.update(self.uow.session, row, payload)
            await emit(self.uow.session, UPDATED, {"id": str(row_id)}, tenant_id=tenant_id)
        return row

    async def delete(self, row_id: UUID, *, tenant_id: UUID) -> None:
        async with self.uow:
            row = await self.crud.get(self.uow.session, row_id, tenant_id=tenant_id)
            if row is None:
                raise NotFound(f"${model} {row_id} 不存在")
            await self.crud.delete(self.uow.session, row)
            await emit(self.uow.session, DELETED, {"id": str(row_id)}, tenant_id=tenant_id)
'''

ROUTER = '''"""${title} 接口。"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from typing import Any

from swiftapi.core.http import Depends, Query, Router

# <idempotency>
from swiftapi.core.http import Request
from swiftapi.core.http.idempotency import HEADER as IDEMPOTENCY_HEADER
from swiftapi.core.http.idempotency import (
    hash_payload,
    load_replay,
    remember,
    replay_response,
)
# </idempotency>
from swiftapi.core.http.pagination import Page, to_page
from swiftapi.core.security.principal import Principal, require_permission
from swiftapi.core.tenant.context import current_tenant_id
from swiftapi.db import UnitOfWork
from ${project}.resources.${name}.schemas import ${model}Create, ${model}Out, ${model}Update
from ${project}.resources.${name}.service import ${model}Service

router = Router(prefix="/${prefix}", tags=("${prefix}",))
ENDPOINT = "POST /${prefix}"

Uow = Annotated[UnitOfWork, Depends("uow")]


def _service(uow: Uow) -> ${model}Service:
    return ${model}Service(uow)


# <idempotency>
@router.post("", summary="创建${title}", status_code=201, response_model=${model}Out)
async def create(
    payload: ${model}Create,
    request: Request,
    uow: Uow,
    principal: Annotated[Principal, Depends(require_permission("${project}:write"))],
) -> Any:
    """支持 Idempotency-Key：同 key 同体重放，同 key 异体 409。"""
    tenant_id = current_tenant_id()
    key = request.headers.get(IDEMPOTENCY_HEADER)
    service = _service(uow)

    async with uow:
        fingerprint = hash_payload(payload) if key else ""
        if key:
            replay = await load_replay(
                uow.session,
                tenant_id=tenant_id,
                key=key,
                endpoint=ENDPOINT,
                request_hash=fingerprint,
            )
            if replay is not None:
                return replay_response(replay)

        row = await service.create_in_session(uow.session, payload, tenant_id=tenant_id)
        result = ${model}Out.model_validate(row)

        if key:
            await remember(
                uow.session,
                tenant_id=tenant_id,
                key=key,
                endpoint=ENDPOINT,
                request_hash=fingerprint,
                status_code=201,
                body=result.model_dump(mode="json"),
            )

    return result
# </idempotency>

# <plain>
@router.post("", summary="创建${title}", status_code=201, response_model=${model}Out)
async def create(
    payload: ${model}Create,
    uow: Uow,
    principal: Annotated[Principal, Depends(require_permission("${project}:write"))],
) -> ${model}Out:
    async with uow:
        row = await _service(uow).create_in_session(
            uow.session, payload, tenant_id=current_tenant_id()
        )
        result = ${model}Out.model_validate(row)
    return result
# </plain>


@router.get("", summary="${title}列表", response_model=Page[${model}Out])
async def list_rows(
    uow: Uow,
    principal: Annotated[Principal, Depends(require_permission("${project}:read"))],
    limit: Annotated[int, Query(20)] = 20,
    offset: Annotated[int, Query(0)] = 0,
) -> Page[${model}Out]:
    rows, total = await _service(uow).list(
        tenant_id=current_tenant_id(), limit=limit, offset=offset
    )
    return to_page(rows, total, limit=limit, offset=offset, schema=${model}Out)


@router.get("/{row_id}", summary="${title}详情", response_model=${model}Out)
async def get_row(
    row_id: UUID,
    uow: Uow,
    principal: Annotated[Principal, Depends(require_permission("${project}:read"))],
) -> ${model}Out:
    row = await _service(uow).get(row_id, tenant_id=current_tenant_id())
    return ${model}Out.model_validate(row)


@router.patch("/{row_id}", summary="更新${title}", response_model=${model}Out)
async def update_row(
    row_id: UUID,
    payload: ${model}Update,
    uow: Uow,
    principal: Annotated[Principal, Depends(require_permission("${project}:write"))],
) -> ${model}Out:
    row = await _service(uow).update(row_id, payload, tenant_id=current_tenant_id())
    return ${model}Out.model_validate(row)


@router.delete("/{row_id}", summary="删除${title}", status_code=204)
async def delete_row(
    row_id: UUID,
    uow: Uow,
    principal: Annotated[Principal, Depends(require_permission("${project}:write"))],
) -> None:
    await _service(uow).delete(row_id, tenant_id=current_tenant_id())
'''

TEST = '''"""$title 接口测试（由 swiftapi new resource 生成，可直接运行）。

    pytest $project/resources/$name/test_api.py -q
"""

from __future__ import annotations

import asyncio
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import jwt
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from swiftapi.config.settings import Settings  # noqa: E402
from swiftapi.core.db.engine import create_database  # noqa: E402
from swiftapi.db import BaseModel  # noqa: E402
from $project.app import create_app  # noqa: E402

SECRET = "$project-dev-secret-please-rotate-32"
BASE = "/api/v1/$prefix"


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        app={"env": "test"},
        database={"url": f"sqlite+aiosqlite:///{tmp_path}/api.db"},
        tenant={"enabled": True, "resolver": ["jwt"], "default_slug": "acme"},
        security={"jwt_algorithm": "HS256", "jwt_private_key": SECRET, "allow_insecure": True},
        admin={"enabled": False},
        docs={"enabled": False},
        observability={"log_level": "WARNING", "log_format": "console"},
    )


def _token(role: str = "agent", tenant: str = "acme") -> str:
    return jwt.encode(
        {
            "sub": str(uuid.uuid4()),
            "roles": [role],
            "tid": tenant,
            "iss": "swiftapi",
            "aud": "swiftapi",
            "exp": datetime.now(UTC) + timedelta(minutes=5),
        },
        SECRET,
        algorithm="HS256",
    )


async def _prepare(tmp_path: Path):
    """一个测试内共享一个库（不要每次请求都重建，否则数据不落库）。"""
    settings = _settings(tmp_path)
    database = create_database(settings)
    async with database.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.drop_all)
        await connection.run_sync(BaseModel.metadata.create_all)
    await database.aclose()

    app = create_app(settings)
    app.state.tenant_catalog.register("acme")
    app.state.tenant_catalog.register("beta")
    return app


async def _request(
    app,
    method: str,
    path: str,
    *,
    json_body=None,
    role: str = "agent",
    tenant: str = "acme",
    extra_headers: dict[str, str] | None = None,
):
    headers = {"authorization": f"Bearer {_token(role, tenant)}"}
    headers.update(extra_headers or {})
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        return await client.request(method, path, json=json_body, headers=headers)


def test_crud_roundtrip(tmp_path: Path) -> None:
    async def scenario() -> None:
        app = await _prepare(tmp_path)

        created = await _request(app, "POST", BASE, json_body={"name": "demo"})
        assert created.status_code == 201, created.text
        row_id = created.json()["id"]

        listed = await _request(app, "GET", BASE)
        assert listed.status_code == 200
        assert listed.json()["total"] == 1

        fetched = await _request(app, "GET", f"{BASE}/{row_id}")
        assert fetched.status_code == 200

        patched = await _request(app, "PATCH", f"{BASE}/{row_id}", json_body={"name": "renamed"})
        assert patched.json()["name"] == "renamed"

        deleted = await _request(app, "DELETE", f"{BASE}/{row_id}")
        assert deleted.status_code == 204

    asyncio.run(scenario())


# <idempotency>
def test_idempotent_replay(tmp_path: Path) -> None:
    async def scenario() -> None:
        app = await _prepare(tmp_path)
        headers = {"idempotency-key": "order-once-1"}

        first = await _request(app, "POST", BASE, json_body={"name": "once"}, extra_headers=headers)
        assert first.status_code == 201

        second = await _request(app, "POST", BASE, json_body={"name": "once"}, extra_headers=headers)
        assert second.status_code == 201
        assert second.headers.get("idempotent-replayed") == "true"
        assert second.json()["id"] == first.json()["id"]

        conflict = await _request(
            app, "POST", BASE, json_body={"name": "different"}, extra_headers=headers
        )
        assert conflict.status_code == 409
        assert conflict.json()["code"] == "IDEMPOTENCY_KEY_REUSED"

        listed = await _request(app, "GET", BASE)
        assert listed.json()["total"] == 1, "重复提交不得产生第二条记录"

    asyncio.run(scenario())
# </idempotency>


def test_cross_tenant_is_404(tmp_path: Path) -> None:
    async def scenario() -> None:
        app = await _prepare(tmp_path)
        created = await _request(app, "POST", BASE, json_body={"name": "tenant-a"})
        row_id = created.json()["id"]
        other = await _request(app, "GET", f"{BASE}/{row_id}", tenant="beta")
        assert other.status_code == 404

    asyncio.run(scenario())
'''

INIT = '''"""${title} 资源（由 swiftapi new resource 生成）。"""
'''

FILES = {
    "__init__.py": INIT,
    "model.py": MODEL,
    "schemas.py": SCHEMAS,
    "service.py": SERVICE,
    "router.py": ROUTER,
    "test_api.py": TEST,
}


@resource_app.command("resource")
def create_resource(
    name: str = typer.Argument(..., help="资源名（蛇形单数，如 order）"),
    project: str = typer.Option(..., "--project", help="项目包名"),
    path: Path = typer.Option(Path("."), "--path", "-p", help="项目所在父目录"),
    prefix: str = typer.Option("", "--prefix", help="URL 前缀，默认 <name>s"),
    dry_run: bool = typer.Option(False, "--dry-run", help="只打印文件名"),
    idempotency: bool = typer.Option(
        True, "--idempotency/--no-idempotency", help="POST 是否支持 Idempotency-Key"
    ),
) -> None:
    """生成 model / schemas / service / router / test_api 五件套。"""
    project_dir = Path(path) / project
    if not project_dir.is_dir():
        console.print(f"[red]找不到项目目录: {project_dir}[/red]")
        raise typer.Exit(code=1)

    package_dir = project_dir / "resources" / name
    if package_dir.exists():
        console.print(f"[red]资源已存在: {package_dir}[/red]")
        raise typer.Exit(code=1)

    context = {
        "title": name.replace("_", " "),
        "model": _camel(name),
        "name": name,
        "table": name,
        "project": project,
        "prefix": prefix or f"{name}s",
    }

    if dry_run:
        console.print("\n".join(f"resources/{name}/{filename}" for filename in FILES))
        return

    package_dir.mkdir(parents=True)
    for filename, template in FILES.items():
        content = string.Template(template).substitute(**context)
        content = _render_variant(content, idempotency=idempotency)
        (package_dir / filename).write_text(content, encoding="utf-8")

    check = subprocess.run(
        [sys.executable, "-m", "compileall", "-q", str(package_dir)],
        capture_output=True,
        text=True,
    )
    if check.returncode != 0:
        console.print(f"[red]生成物编译失败：{check.stderr}[/red]")
        raise typer.Exit(code=1)

    console.print(f"[green]已生成[/green] {package_dir}（{len(FILES)} 个文件）")
    console.print(
        f"下一步：\n"
        f"  1) 迁移：swiftapi db revision --models {project}.models -m 'add {name}'\n"
        f"  2) 测试：pytest {project}/resources/{name}/test_api.py -q"
    )
