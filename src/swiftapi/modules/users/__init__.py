"""users 模块：五层结构（api / schema / model / crud / service）。"""

from __future__ import annotations

from swiftapi.core.http import Router
from swiftapi.modules.users.api.users import router as _users

router = Router(prefix="/users")
router.include_router(_users)

__all__ = ["router"]
