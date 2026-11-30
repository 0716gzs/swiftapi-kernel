"""分页契约：`Page[T]` 泛型 + 参数校验（架构文档 §14.1）。

offset 分页用于前 10 万行；更深的翻页由游标分页承担（P3 提供）。
"""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel, Field

from swiftapi.core.validation.base import StrictModel

DEFAULT_LIMIT = 20
MAX_LIMIT = 100


class PageParams(StrictModel):
    limit: int = Field(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT)
    offset: int = Field(default=0, ge=0)


class Page[ItemT](StrictModel):
    items: list[ItemT]
    total: int = Field(ge=0)
    limit: int = Field(ge=1)
    offset: int = Field(ge=0)

    @property
    def has_next(self) -> bool:
        return self.offset + len(self.items) < self.total

    @classmethod
    def build(cls, items: list[ItemT], total: int, *, limit: int, offset: int) -> Page[ItemT]:
        return cls(items=items, total=total, limit=limit, offset=offset)


def to_page[ItemT: BaseModel](
    rows: Sequence[object],
    total: int,
    *,
    limit: int,
    offset: int,
    schema: type[ItemT],
) -> Page[ItemT]:
    """ORM 行 → `Page[Out]`：省掉每个列表接口手写 dict 的样板。"""
    return Page.build(
        [schema.model_validate(row) for row in rows],
        total,
        limit=limit,
        offset=offset,
    )


__all__ = ["DEFAULT_LIMIT", "MAX_LIMIT", "Page", "PageParams", "to_page"]
