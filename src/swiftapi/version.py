"""版本号单一来源：供 app、CLI、指标共用，避免各处硬编码。"""

from __future__ import annotations

from typing import Final

__version__: Final[str] = "0.1.0"
API_PREFIX: Final[str] = "/api/v1"
