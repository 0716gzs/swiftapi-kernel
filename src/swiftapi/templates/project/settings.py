"""项目配置（`swiftapi new project` 布局）：不写在内核里。"""

settings = {
    "app": {"name": "__PROJECT__", "env": "dev"},
    "server": {"max_request_body_bytes": 6 * 1024 * 1024},
    "database": {"url": "sqlite+aiosqlite:///./__PROJECT__.db"},
    "tenant": {"enabled": True, "resolver": ["jwt", "header"], "default_slug": "acme"},
    "security": {
        "jwt_algorithm": "HS256",
        "jwt_private_key": "__PROJECT__-dev-secret-please-rotate-32",
        "allow_insecure": True,  # 仅开发；生产强制 RS256
    },
    "admin": {"enabled": True},
    "uploads": {"max_bytes": 5 * 1024 * 1024},
    "docs": {"enabled": True, "title": "Helpdesk API"},
    "observability": {"log_level": "INFO", "log_format": "console"},
}
