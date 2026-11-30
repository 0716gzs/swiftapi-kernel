"""契约基类：所有请求/响应/事件模型都继承它（架构文档 §14.2）。

`extra="forbid"` 是最重要的一条：多传字段直接 422，而不是静默丢弃——
静默丢弃会让前端拼错的字段永远发现不了。
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class StrictModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        validate_assignment=True,
    )


class OutModel(StrictModel):
    """响应模型基类：允许直接从 ORM 对象构造（`OutModel.model_validate(obj)`）。"""

    model_config = ConfigDict(extra="forbid", from_attributes=True)


class EventModel(StrictModel):
    """领域事件：不可变，避免消费端误改。"""

    model_config = ConfigDict(extra="forbid", frozen=True)


__all__ = ["EventModel", "OutModel", "StrictModel"]
