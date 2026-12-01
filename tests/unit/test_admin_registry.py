"""后台注册表：新建/编辑字段白名单分离。"""

from __future__ import annotations

from pydantic import BaseModel

from swiftapi.core.admin.registry import AdminModel


class EditForm(BaseModel):
    title: str | None = None


class CreateForm(BaseModel):
    title: str


def test_create_form_schema_falls_back_to_form_schema() -> None:
    item = AdminModel(slug="note", model=object, form_schema=EditForm)
    assert item.create_form_schema is EditForm


def test_create_form_schema_prefers_create_schema() -> None:
    item = AdminModel(slug="note", model=object, form_schema=EditForm, create_schema=CreateForm)
    assert item.create_form_schema is CreateForm


def test_create_form_schema_is_none_without_any_schema() -> None:
    item = AdminModel(slug="note", model=object, form_schema=None)
    assert item.create_form_schema is None
