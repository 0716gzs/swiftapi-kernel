"""Django 风格 settings：一个真实项目自己的配置模块（不写在内核里）。"""

settings = {
    "app": {"name": "__PROJECT__", "env": "dev"},
    "database": {"url": "sqlite+aiosqlite:///./__PROJECT__.db"},
    "tenant": {"enabled": True, "resolver": ["jwt", "header"], "default_slug": "acme"},
    "security": {
        "jwt_algorithm": "HS256",
        "jwt_private_key": "__PROJECT__-dev-secret-please-rotate-32",
        "allow_insecure": True,  # 仅开发；生产强制 RS256
    },
    "admin": {"enabled": True},
    "docs": {"enabled": True, "title": "Helpdesk API"},
    "observability": {"log_level": "INFO", "log_format": "console"},
}
