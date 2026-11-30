"""Django 风格 settings：一个真实项目自己的配置模块（不写在内核里）。"""

settings = {
    "app": {"name": "helpdesk", "env": "dev"},
    "database": {"url": "sqlite+aiosqlite:///./helpdesk.db"},
    "tenant": {"enabled": True, "resolver": ["jwt", "header"], "default_slug": "acme"},
    "security": {
        "jwt_algorithm": "HS256",
        "jwt_private_key": "helpdesk-dev-secret-please-rotate-32",
        "allow_insecure": True,  # 仅开发；生产强制 RS256
    },
    "admin": {"enabled": True, "title": "工单管理后台"},
    "docs": {"enabled": True, "title": "Helpdesk API"},
    "observability": {
        "log_level": "INFO",
        "log_format": "console",
        "log_to_file": True,
        "log_dir": "logs",
    },
}
