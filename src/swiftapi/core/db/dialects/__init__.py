"""方言适配器包。"""

from __future__ import annotations

from swiftapi.core.db.dialects.base import Capability, DialectAdapter, UnsupportedDialectError
from swiftapi.core.db.dialects.registry import capabilities_of, get_adapter

__all__ = ["Capability", "DialectAdapter", "UnsupportedDialectError", "capabilities_of", "get_adapter"]
