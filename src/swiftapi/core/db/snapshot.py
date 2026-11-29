"""结构快照：模型层的"可比较表示"。

迁移引擎（P2）消费它做 diff；现在先提供最小可用的内省能力，
供 `db check` 与测试断言使用。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class ColumnSnapshot:
    name: str
    type: str
    nullable: bool
    primary_key: bool
    has_default: bool


@dataclass(frozen=True, slots=True)
class TableSnapshot:
    namespace: str
    name: str
    qualified_name: str
    tenant_scoped: bool
    columns: tuple[ColumnSnapshot, ...] = ()
    indexes: tuple[str, ...] = field(default_factory=tuple)
    unique_constraints: tuple[str, ...] = field(default_factory=tuple)

    @property
    def column_names(self) -> tuple[str, ...]:
        return tuple(c.name for c in self.columns)
