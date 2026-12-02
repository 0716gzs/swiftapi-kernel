"""契约层：Create / Update / Out，继承 `StrictModel` / `OutModel`。"""

from __future__ import annotations

from __PROJECT__.apps.__APP__.schema.__ENTITY__ import (
    __ENTITY_CLASS__Create,
    __ENTITY_CLASS__Out,
    __ENTITY_CLASS__Update,
)

__all__ = ["__ENTITY_CLASS__Create", "__ENTITY_CLASS__Out", "__ENTITY_CLASS__Update"]
