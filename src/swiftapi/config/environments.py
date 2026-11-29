"""环境差异：只描述"不同环境读哪些文件、如何判定"，不做业务判断。"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from swiftapi.config.settings import Env

if TYPE_CHECKING:  # pragma: no cover
    from swiftapi.config.settings import Settings

# 从低到高优先级（后加载的覆盖先加载的）
ENV_FILE_CANDIDATES: Final[tuple[str, ...]] = (".env",)

# 各环境推荐覆盖的变量前缀（仅用于文档与 CLI 提示）
ENV_OVERRIDES: Final[dict[Env, tuple[str, ...]]] = {
    Env.DEV: ("SWIFTAPI__APP__DEBUG",),
    Env.TEST: ("SWIFTAPI__DATABASE__URL", "SWIFTAPI__CACHE__ENABLED"),
    Env.STAGING: ("SWIFTAPI__OBSERVABILITY__LOG_FORMAT",),
    Env.PROD: (
        "SWIFTAPI__SECURITY__JWT_PRIVATE_KEY",
        "SWIFTAPI__SECURITY__CORS_ALLOW_ORIGINS",
        "SWIFTAPI__DOCS__ENABLED",
    ),
}


def is_production(settings: Settings) -> bool:
    """生产判定集中在一处，避免各处写 `== "prod"`。"""
    return settings.app.env is Env.PROD


def is_local(settings: Settings) -> bool:
    return settings.app.env in (Env.DEV, Env.TEST)


def env_label(settings: Settings) -> str:
    return f"{settings.app.name}@{settings.app.env}"
