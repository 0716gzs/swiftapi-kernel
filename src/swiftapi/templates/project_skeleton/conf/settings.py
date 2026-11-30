"""项目配置（Django 风格）：`SWIFTAPI_SETTINGS_MODULE=__PROJECT__.conf.settings`。

优先级：显式传参 > 环境变量 `SWIFTAPI__*` > .env > 本文件 > 内核默认。
"""

from __future__ import annotations

settings = {
    "app": {"name": "__PROJECT__", "env": "dev"},
    "server": {"host": "127.0.0.1", "port": 8001, "workers": 1},
    "database": {"url": "sqlite+aiosqlite:///./__PROJECT__.db"},
    "tenant": {"enabled": False},
    "admin": {"enabled": True},
    "docs": {"enabled": True, "title": "__PROJECT__ API"},
    "security": {
        "jwt_algorithm": "HS256",
        "jwt_private_key": "__PROJECT__-dev-secret-please-rotate-32",
        "allow_insecure": True,  # 生产必须 RS256
    },
    "observability": {"log_level": "INFO", "log_format": "console"},
}
