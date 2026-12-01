"""数据库错误映射：唯一冲突 409、库不可用 503，且都不回显 SQL。"""

from __future__ import annotations

from pathlib import Path

import httpx
from sqlalchemy.orm import Mapped, mapped_column

from swiftapi.app.factory import build_app
from swiftapi.config.settings import Settings
from swiftapi.db import BaseModel, ShortText, TenantScopedModel


class Code(TenantScopedModel):
    __tablename__ = "err_code"
    __module_schema__ = "err"
    id: Mapped[str] = mapped_column(ShortText(20), primary_key=True)
    label: Mapped[str] = mapped_column(ShortText(40))


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        app={"env": "test"},
        database={"url": f"sqlite+aiosqlite:///{tmp_path}/err.db"},
        tenant={"enabled": False},
        docs={"enabled": False},
        observability={"log_level": "ERROR", "log_format": "json", "log_console": False},
    )


async def test_unique_violation_is_409_without_sql(tmp_path: Path) -> None:
    app = build_app(_settings(tmp_path), include_builtin_modules=False)
    async with app.state.database.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.create_all)

    @app.post("/codes")
    async def create(payload: dict) -> dict[str, str]:
        from swiftapi.core.db.unit_of_work import UnitOfWork

        uow = UnitOfWork(app.state.database.session_factory)
        async with uow:
            uow.session.add(Code(id=str(payload["id"]), label="x"))
        return {"ok": "1"}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as client:
        assert (await client.post("/codes", json={"id": "dup"})).status_code == 200
        response = await client.post("/codes", json={"id": "dup"})

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "CONFLICT"
    for leak in ("INSERT", "err_code", "UNIQUE", "sqlite"):
        assert leak not in response.text
