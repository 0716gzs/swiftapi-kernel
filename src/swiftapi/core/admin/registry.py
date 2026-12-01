"""后台注册表：显式注册，不做自动扫描（与路由注册同一原则）。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel as PydanticModel


@dataclass(frozen=True, slots=True)
class AdminModel:
    slug: str
    model: type[Any]
    form_schema: type[PydanticModel] | None
    list_fields: tuple[str, ...] = ()  # 空 = 展示模型的全部列
    search_field: str | None = None
    can_edit: bool = True
    title: str | None = None

    @property
    def label(self) -> str:
        return self.title or self.slug

    @property
    def table_name(self) -> str:
        return str(getattr(self.model, "__tablename__", self.model.__name__.lower()))


class AdminRegistry:
    def __init__(self) -> None:
        self._items: dict[str, AdminModel] = {}

    def register(self, item: AdminModel) -> None:
        if item.slug in self._items:
            raise ValueError(f"后台模型重复注册: {item.slug}")
        self._items[item.slug] = item

    def get(self, slug: str) -> AdminModel | None:
        return self._items.get(slug)

    def all(self) -> list[AdminModel]:
        return list(self._items.values())


__all__ = ["AdminModel", "AdminRegistry"]
