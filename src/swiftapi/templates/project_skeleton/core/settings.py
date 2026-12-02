"""项目配置：`SWIFTAPI_SETTINGS_MODULE=__PROJECT__.core.settings`。

优先级：显式传参 > 环境变量 `SWIFTAPI__*` > .env > 本文件 > 内核默认。
放在 core/ 下是为了和"业务代码"分开：配置改动只碰这一个文件。
"""

from __future__ import annotations

settings = {
    "app": {"name": "__PROJECT__", "env": "dev"},
    "server": {
        "host": "127.0.0.1",
        "port": 8001,
        "workers": 1,
        "max_request_body_bytes": 6 * 1024 * 1024,  # 必须 >= uploads.max_bytes
    },
    "database": {"url": "sqlite+aiosqlite:///./__PROJECT__.db"},
    # Outbox 中继：业务事件写进 outbox 表后，由 lifespan 周期投递到总线。
    # 单实例开发用进程内总线即可；多副本生产换 redis_streams/rabbitmq。
    "messaging": {
        "enabled": False,
        "backend": "inprocess",
        "outbox_relay_enabled": False,
        "outbox_relay_interval_s": 1.0,
    },
    "tenant": {"enabled": False},
    "docs": {"enabled": True, "title": "__PROJECT__ API"},
    "security": {
        "jwt_algorithm": "HS256",
        "jwt_private_key": "__PROJECT__-dev-secret-please-rotate-32",
        "allow_insecure": True,  # 生产必须 RS256
    },
    "admin": {
        "enabled": True,
        "throttle_prune_enabled": True,      # 进程内定时清理登录节流表
        "throttle_prune_interval_s": 21600,  # 6 小时
        "throttle_retention_s": 86400,       # 保留 1 天
    },
    "uploads": {
        "enabled": True,
        "max_bytes": 5 * 1024 * 1024,
        "max_parts": 10,
        "allowed_types": ["image/png", "image/jpeg", "application/pdf"],
        "streaming": True,
        "scan_timeout_s": 5.0,
    },
    "outbound": {
        "allow_private": False,       # SSRF：默认禁止访问内网/元数据
        "allowed_hosts": [],          # 例：["api.stripe.com"]
        "check_dns": True,
        "timeout_s": 2.0,
    },
    "observability": {
        "log_level": "INFO",
        "log_format": "console",      # 控制台人读；落盘始终 JSON
        "log_to_file": True,          # app/access/crud/error 四路分文件
        "log_dir": "logs",
        "log_max_bytes": 10 * 1024 * 1024,
        "log_backup_count": 5,
        "log_sql": True,              # 执行过的 SQL 落到 logs/sql.log（不含参数值）
        "log_sql_max_chars": 2000,
        # 每 7 天把 logs/ 压缩到 logs/archive/YYYYmmddHHMMSS.zip，然后清空原日志
        "log_archive_enabled": True,
        "log_archive_dir": "logs/archive",
        "log_archive_interval_days": 7,
        # 请求体采样日志（默认 5%，落盘前脱敏）
        "log_request_body": True,
        "log_request_body_sample_ratio": 0.05,
        "log_request_body_max_per_minute": 600,   # 集群预算/分钟，0=不限
        "log_request_body_replicas": 1,           # 副本数：预算按它均摊
        # 业务自定义脱敏字段（叠加在内置列表上，大小写不敏感）
        "log_mask_keys": ["身份证号", "bankAccount"],
    },
}
