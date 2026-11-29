"""双基类模型层：BaseModel 与 TenantScopedModel 的分工（架构文档 §17.5）。"""

from __future__ import annotations

from uuid import UUID

import pytest
from sqlalchemy.orm import Mapped, mapped_column

from swiftapi.db import (
    BaseModel,
    ShortText,
    SoftDeleteMixin,
    TenantScopedModel,
    TimestampMixin,
    UUIDType,
    VersionMixin,
)


class Country(BaseModel):
    __tablename__ = "country"
    __module_schema__ = "platform"

    code: Mapped[str] = mapped_column(ShortText(2), primary_key=True)
    name: Mapped[str] = mapped_column(ShortText(64))


class Invoice(TenantScopedModel, TimestampMixin, SoftDeleteMixin, VersionMixin):
    __tablename__ = "invoice"

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True)
    number: Mapped[str] = mapped_column(ShortText(32), unique=True)


def test_base_model_has_no_tenant_column() -> None:
    columns = {column.name for column in Country.__table__.columns}
    assert "tenant_id" not in columns
    assert Country.__tenant_scoped__ is False


def test_tenant_model_adds_tenant_column() -> None:
    columns = {column.name for column in Invoice.__table__.columns}
    assert "tenant_id" in columns
    assert Invoice.__tenant_scoped__ is True


def test_mixins_add_columns() -> None:
    columns = {column.name for column in Invoice.__table__.columns}
    assert {"created_at", "updated_at", "deleted_at", "version"} <= columns


def test_snapshot_shape() -> None:
    snapshot = Invoice.__snapshot__()
    assert snapshot.qualified_name == "public.invoice"
    assert snapshot.tenant_scoped is True
    assert "tenant_id" in snapshot.column_names
    assert snapshot.indexes  # tenant_id 自动建索引


def test_index_naming_convention() -> None:
    assert "ix_invoice_tenant_id" in Invoice.__snapshot__().indexes
    assert "pk_invoice" in Invoice.__snapshot__().unique_constraints


def test_tenant_model_rejects_duplicate_tenant_id() -> None:
    with pytest.raises(TypeError) as exc:

        class BadTenant(TenantScopedModel):
            __tablename__ = "bad_tenant"
            id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True)
            tenant_id: Mapped[UUID] = mapped_column(UUIDType)

    assert "tenant_id 由基类提供" in str(exc.value)


def test_plain_model_rejects_tenant_id() -> None:
    with pytest.raises(TypeError) as exc:

        class BadPlain(BaseModel):
            __tablename__ = "bad_plain"
            id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True)
            tenant_id: Mapped[UUID] = mapped_column(UUIDType)

    assert "__allow_tenant_column__" in str(exc.value)


def test_audit_style_model_can_opt_in() -> None:
    class LegacyAudit(BaseModel):
        __tablename__ = "legacy_audit"
        __allow_tenant_column__ = True

        id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True)
        tenant_id: Mapped[UUID | None] = mapped_column(UUIDType, nullable=True)

    columns = {column.name for column in LegacyAudit.__table__.columns}
    assert "tenant_id" in columns
    assert LegacyAudit.__tenant_scoped__ is False
