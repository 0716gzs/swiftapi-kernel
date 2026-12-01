"""mall 项目配置（Django 风格）。

    SWIFTAPI_SETTINGS_MODULE=mall.conf.settings

优先级：显式传参 > `SWIFTAPI__*` 环境变量 > .env > 本文件 > 内核默认。
本文件是**唯一**配置来源；业务代码里禁止 `os.getenv`。
"""

from __future__ import annotations

settings = {
    "app": {"name": "mall", "env": "dev"},
    "server": {
        "host": "127.0.0.1",
        "port": 8001,
        "workers": 1,  # SQLite 单写者：workers 必须为 1
        "max_request_body_bytes": 6 * 1024 * 1024,
        "request_timeout_s": 5.0,
    },
    "database": {
        "url": "sqlite+aiosqlite:///./mall.db",
        "pool_size": 5,
        "statement_timeout_ms": 2_000,
    },
    # 多租户：JWT 的 tid claim 优先；开发期允许 x-tenant-id 便于 curl 调试。
    # 生产必须 trust_header=False（只有网关会剥离客户端头时才可开启）。
    "tenant": {
        "enabled": True,
        "strategy": "row",
        "resolver": ["jwt", "header"],
        "trust_header": True,
        "default_slug": "acme",
        "require_resolved": True,
    },
    "cache": {
        "enabled": True,
        "backend": "memory",  # 生产多副本必须换 redis
        "namespace": "mall",
        "default_ttl_s": 60,
    },
    "messaging": {
        "enabled": True,
        "backend": "inprocess",  # 单实例开发；生产换 redis_streams/rabbitmq
        "outbox_relay_enabled": True,
        "outbox_relay_interval_s": 0.5,
    },
    "security": {
        "jwt_algorithm": "HS256",  # 仅开发；生产必须 RS256
        "jwt_private_key": "mall-dev-secret-please-rotate-32chars",
        "allow_insecure": True,
        "cors_allow_origins": ["http://localhost:5173"],
        "rate_limit": {"enabled": True, "ip_rps": 200, "user_rps": 100, "tenant_rps": 1000},
    },
    "admin": {
        "enabled": True,
        "title": "Mall 运营后台",
        "throttle_prune_enabled": True,
    },
    "docs": {"enabled": True, "title": "Mall API（商品 / 订单）"},
    "uploads": {
        "enabled": True,
        "max_bytes": 5 * 1024 * 1024,
        "max_parts": 10,
        "allowed_types": ["image/png", "image/jpeg"],
        "streaming": True,
    },
    "outbound": {"allow_private": False, "timeout_s": 2.0},
    "observability": {
        "log_level": "INFO",
        "log_format": "console",
        "log_to_file": True,
        "log_dir": "logs",
        "log_sql": True,
        "log_sql_max_chars": 2000,
        "log_archive_enabled": True,
        "log_request_body": False,
    },
}
