"""查询级隔离：给所有 SELECT 自动注入 tenant_id 条件（架构文档 §17.5）。

这是"结构性保证"而非"记得写 where"：
- 默认注入；
- 只有显式 `execution_options(skip_tenant_filter=True)` 才绕过（平台级/迁移代码）。

注意：显式传 `tenant_id` 的 CRUD 仍是主路径（fail closed），本层是纵深防御。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import event
from sqlalchemy.orm import ORMExecuteState, Session, with_loader_criteria

from swiftapi.core.db.tenant_model import TenantScopedModel
from swiftapi.core.tenant.context import current_tenant

_installed = False


def install_tenant_isolation() -> None:
    global _installed
    if _installed:
        return
    _installed = True

    @event.listens_for(Session, "do_orm_execute")
    def _add_tenant_filter(execute_state: ORMExecuteState) -> None:  # pragma: no cover - 事件回调
        if not execute_state.is_select:
            return
        if execute_state.execution_options.get("skip_tenant_filter"):
            return
        context = current_tenant()
        if context is None:
            return
        tenant_id: Any = context.id
        execute_state.statement = execute_state.statement.options(
            with_loader_criteria(
                TenantScopedModel,
                lambda cls: cls.tenant_id == tenant_id,
                include_aliases=True,
            )
        )


__all__ = ["install_tenant_isolation"]
