"""统一配置中心：全项目唯一的 Settings。

设计约束（见架构文档 §12）：
1. 单一来源：只有这里定义配置字段，其他模块通过 DI 拿到实例；
2. 启动即校验：类型、范围、跨字段一致性、后端组合合法性；
3. 不可变：frozen=True，运行期修改直接抛错；
4. 可解释：redacted_summary() 输出生效组合，便于排障。
"""

from __future__ import annotations

import hashlib
import importlib
import os
import sys
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal, Self
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

from swiftapi.config.constants import SUPPORTED_DB_SCHEMES

# 风格的"用户配置文件"入口：SWIFTAPI_SETTINGS_MODULE=myproject.settings
SETTINGS_MODULE_ENV = "SWIFTAPI_SETTINGS_MODULE"
_active_module: str | None = None
#: 最近一次加载的来源信息（CLI 排障用：到底读了哪个配置文件、连的哪个库）
_last_source: dict[str, Any] = {}


def active_settings_source() -> dict[str, Any]:
    return dict(_last_source)


def describe_database(settings: Settings) -> str:
    """把库目标描述成人能读的一行（sqlite 显示绝对路径）。"""
    url = settings.database.url.get_secret_value()
    if settings.database.dialect == "sqlite":
        raw = url.split("///", 1)[-1].lstrip("/")
        path = Path(raw)
        absolute = path if path.is_absolute() else (Path.cwd() / path)
        return f"sqlite {absolute.resolve()}"
    host = urlsplit(url).hostname or "?"
    return f"{settings.database.dialect} {host}:{urlsplit(url).port or ''}"


class Env(StrEnum):
    DEV = "dev"
    TEST = "test"
    STAGING = "staging"
    PROD = "prod"


class CacheBackend(StrEnum):
    REDIS = "redis"
    MONGODB = "mongodb"
    MEMORY = "memory"
    DISABLED = "disabled"


class MessagingBackend(StrEnum):
    REDIS_STREAMS = "redis_streams"
    RABBITMQ = "rabbitmq"
    INPROCESS = "inprocess"
    DISABLED = "disabled"


class TenantStrategy(StrEnum):
    ROW = "row"
    SCHEMA = "schema"
    DATABASE = "database"
    HYBRID = "hybrid"


class TenantResolver(StrEnum):
    JWT = "jwt"
    HEADER = "header"
    PATH = "path"
    SUBDOMAIN = "subdomain"


class RateLimitBackend(StrEnum):
    AUTO = "auto"
    REDIS = "redis"
    LOCAL = "local"


class LogFormat(StrEnum):
    JSON = "json"
    CONSOLE = "console"


class JwtAlgorithm(StrEnum):
    RS256 = "RS256"
    HS256 = "HS256"


class ConfigGroup(BaseModel):
    """所有配置分组的基类：不可变、禁未知字段。"""

    model_config = ConfigDict(frozen=True, extra="forbid")


class AppSettings(ConfigGroup):
    name: str = "swiftapi"
    env: Env = Env.DEV
    debug: bool = False
    timezone: str = "UTC"


class ServerSettings(ConfigGroup):
    # 默认只监听本机：要暴露到公网请显式设置 0.0.0.0（生产由 start.sh/网关决定）
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    workers: int = Field(default=1, ge=1, le=64)
    root_path: str = ""
    max_request_body_bytes: int = Field(default=1_048_576, ge=1024)
    request_timeout_s: float = Field(default=5.0, gt=0, le=120)
    graceful_shutdown_timeout_s: float = Field(default=25.0, gt=0, le=300)
    access_log: bool = True


class SqliteSettings(ConfigGroup):
    wal: bool = True
    busy_timeout_ms: int = Field(default=5_000, ge=0)


class DatabaseSettings(ConfigGroup):
    """关系型数据层：方言由 URL scheme 推断，不设第二个真相。"""

    url: SecretStr = SecretStr("sqlite+aiosqlite:///./dev.db")
    echo: bool = False
    pool_size: int = Field(default=9, ge=1, le=100)
    max_overflow: int = Field(default=0, ge=0, le=100)
    pool_timeout_s: float = Field(default=5.0, gt=0)
    pool_recycle_s: int = Field(default=1_800, ge=0)
    # 借连接前 ping：能剔除失效连接，但每请求多一次 roundtrip。
    # 直连 PG / 本机可关掉换延迟（稳定性测试：conc20 p50 约减半）。
    pool_pre_ping: bool = True
    statement_timeout_ms: int = Field(default=2_000, ge=100)
    max_connections: int = Field(default=100, ge=1)
    read_replica_urls: list[SecretStr] = Field(default_factory=list)
    replica_lag_tolerance_ms: int = Field(default=1_000, ge=0)
    sqlite: SqliteSettings = Field(default_factory=SqliteSettings)
    # SQLite 单写者 + 无并发能力：生产默认拒绝；本地/边缘场景可显式打开
    allow_sqlite_in_prod: bool = False

    @property
    def dialect(self) -> str:
        scheme = str(self.url.get_secret_value()).split("://", 1)[0]
        return scheme.split("+", 1)[0]

    @property
    def driver(self) -> str:
        scheme = str(self.url.get_secret_value()).split("://", 1)[0]
        return scheme.split("+", 1)[1] if "+" in scheme else ""

    @model_validator(mode="after")
    def _check_scheme(self) -> Self:
        if self.dialect not in SUPPORTED_DB_SCHEMES:
            raise ValueError(
                f"不支持的数据库 scheme: {self.dialect!r}；"
                f"仅支持 {', '.join(SUPPORTED_DB_SCHEMES)}（架构文档 §16.2）"
            )
        return self


class TenantSettings(ConfigGroup):
    enabled: bool = False
    strategy: TenantStrategy = TenantStrategy.ROW
    resolver: list[TenantResolver] = Field(
        default_factory=lambda: [TenantResolver.JWT, TenantResolver.HEADER]
    )
    header_name: str = "x-tenant-id"
    # 只有确认网关会剥离客户端自带的租户头时才可开启（见 docs/security/…）；
    # 默认关闭，否则任何调用方都能靠改请求头切租户。
    trust_header: bool = False
    # 生产环境二次确认：确实由网关剥离 header 时才允许打开 trust_header
    allow_trust_header_in_prod: bool = False
    path_prefix: str = "/t/{tenant}"
    root_domain: str | None = None
    require_resolved: bool = True
    max_pools: int = Field(default=20, ge=1, le=500)
    pool_size_per_tenant: int = Field(default=3, ge=1, le=20)
    # schema 级：PostgreSQL schema 前缀；database 级：连接串模板，用 {tenant} 占位
    schema_prefix: str = Field(default="tenant_", min_length=0, max_length=32)
    database_url_template: SecretStr | None = None
    registry_cache_ttl_s: int = Field(default=60, ge=0)
    default_slug: str = "default"


class CacheSettings(ConfigGroup):
    enabled: bool = False
    backend: CacheBackend = CacheBackend.MEMORY
    url: SecretStr | None = None
    namespace: str = "swiftapi"
    default_ttl_s: int = Field(default=300, ge=0)
    ttl_jitter_ratio: float = Field(default=0.1, ge=0, le=0.5)
    max_connections: int = Field(default=20, ge=1, le=500)


class MessagingSettings(ConfigGroup):
    enabled: bool = False
    backend: MessagingBackend = MessagingBackend.INPROCESS
    url: SecretStr | None = None
    prefetch: int = Field(default=10, ge=1, le=1000)
    max_retries: int = Field(default=12, ge=0, le=100)
    visibility_timeout_s: int = Field(default=30, ge=1)
    dead_letter_ttl_s: int = Field(default=604_800, ge=0)
    # Outbox 中继：把业务事务里写下的事件投递到总线。
    # 默认关闭（进程内总线只适合单实例；多副本时由运维职责决定谁来跑）。
    # 多副本部署请只让一个副本开启，或换 redis_streams/rabbitmq。
    outbox_relay_enabled: bool = False
    outbox_relay_interval_s: float = Field(default=1.0, gt=0, le=60)
    outbox_relay_batch_size: int = Field(default=100, ge=1, le=1000)
    outbox_relay_max_attempts: int = Field(default=12, ge=1, le=100)
    # 租约：中继 claim 一行后占用多久。进程崩溃时其它副本最多等这么久接手。
    outbox_relay_lease_s: float = Field(default=60.0, gt=0, le=3600)


class DocumentSettings(ConfigGroup):
    enabled: bool = False
    uri: SecretStr | None = None
    database: str = "swiftapi"
    collection_prefix: str = ""
    default_ttl_s: int = Field(default=0, ge=0)


class RateLimitSettings(ConfigGroup):
    enabled: bool = True
    backend: RateLimitBackend = RateLimitBackend.AUTO
    ip_rps: int = Field(default=100, ge=0)
    user_rps: int = Field(default=50, ge=0)
    tenant_rps: int = Field(default=500, ge=0)


class SecuritySettings(ConfigGroup):
    jwt_algorithm: JwtAlgorithm = JwtAlgorithm.RS256
    jwt_public_key: SecretStr | None = None
    jwt_private_key: SecretStr | None = None
    # CSRF HMAC 密钥；未配置时回退到 jwt_private_key（生产必须二选一）
    csrf_secret: SecretStr | None = None
    jwt_issuer: str = "swiftapi"
    jwt_audience: str = "swiftapi"
    jwks_url: str | None = None
    jwks_cache_ttl_s: int = Field(default=300, ge=0)
    clock_skew_s: int = Field(default=60, ge=0, le=300)
    access_token_ttl_s: int = Field(default=900, ge=60)
    refresh_token_ttl_s: int = Field(default=1_209_600, ge=60)
    cors_allow_origins: list[str] = Field(default_factory=list)
    trusted_hosts: list[str] = Field(default_factory=lambda: ["*"])
    allow_insecure: bool = False
    rate_limit: RateLimitSettings = Field(default_factory=RateLimitSettings)


class ObservabilitySettings(ConfigGroup):
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_format: LogFormat = LogFormat.JSON
    # ---- 落盘日志（项目默认开，内核默认关，避免库使用者被动写文件） ----
    log_to_file: bool = False
    log_dir: str = "logs"
    log_console: bool = True
    log_max_bytes: int = Field(default=10 * 1024 * 1024, ge=0)
    log_backup_count: int = Field(default=5, ge=0)
    # SQL 日志（公共能力）：把执行过的 SQL + 耗时写进 logs/sql.log
    log_sql: bool = False
    log_sql_max_chars: int = Field(default=2000, ge=100)
    # 归档：每 N 天把 logs/ 下的日志压成一个 zip 存到 log_archive_dir，然后删除原文件
    log_archive_enabled: bool = False
    log_archive_dir: str = "logs/archive"
    log_archive_interval_days: int = Field(default=7, ge=1, le=365)
    # 请求体采样日志（默认关；开启时按比例采样并脱敏）
    log_request_body: bool = False
    log_request_body_sample_ratio: float = Field(default=0.05, ge=0.0, le=1.0)
    log_request_body_max_chars: int = Field(default=2000, ge=100)
    # 采样预算：**集群维度**每分钟最多记多少条请求体（0 = 不限）。
    # 多副本时按 log_request_body_replicas 均摊，避免 N 个副本各写 N 倍。
    log_request_body_max_per_minute: int = Field(default=600, ge=0)
    log_request_body_replicas: int = Field(default=1, ge=1, le=10_000)
    # 业务自定义脱敏字段（叠加在内置列表上，大小写不敏感）
    log_mask_keys: list[str] = Field(default_factory=list)
    otel_enabled: bool = False
    otlp_endpoint: str | None = None
    trace_sample_ratio: float = Field(default=0.1, ge=0.0, le=1.0)
    metrics_enabled: bool = True
    metrics_path: str = "/metrics"

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper_level(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value


class UploadSettings(ConfigGroup):
    """上传策略。`max_bytes` 不能超过 `server.max_request_body_bytes`，否则永远收不到。"""

    enabled: bool = True
    max_bytes: int = Field(default=10 * 1024 * 1024, ge=0)
    max_parts: int = Field(default=10, ge=1, le=1000)
    allowed_types: list[str] = Field(default_factory=list)
    streaming: bool = True
    scan_timeout_s: float = Field(default=5.0, gt=0, le=120)


class OutboundSettings(ConfigGroup):
    """出站（SSRF 防护）默认策略。业务可构造 OutboundClient 覆盖。"""

    allow_private: bool = False
    allowed_hosts: list[str] = Field(default_factory=list)
    check_dns: bool = True
    timeout_s: float = Field(default=2.0, gt=0, le=60)


class AdminSettings(ConfigGroup):
    enabled: bool = False
    path: str = "/admin"
    title: str = "管理后台"
    page_size: int = Field(default=50, ge=10, le=200)
    ip_allowlist: list[str] = Field(default_factory=list)
    session_ttl_s: int = Field(default=1_800, ge=60)
    # 登录保护：连续失败 N 次后锁定 M 分钟（按账号计数，落库可跨进程）
    login_max_attempts: int = Field(default=5, ge=1, le=100)
    lockout_s: int = Field(default=900, ge=0, le=86_400)
    # 按来源 IP 的登录节流：防"每个账号试 4 次"的密码喷洒
    login_ip_max_attempts: int = Field(default=20, ge=1, le=10_000)
    login_ip_window_s: int = Field(default=300, ge=1, le=86_400)
    login_ip_block_s: int = Field(default=900, ge=0, le=86_400)
    # 内置定时清理登录节流表（部署时不用再配 cron）
    throttle_prune_enabled: bool = True
    throttle_prune_interval_s: int = Field(default=21_600, ge=60, le=604_800)
    throttle_retention_s: int = Field(default=86_400, ge=3_600, le=2_592_000)
    require_mfa: bool = False


class DocsSettings(ConfigGroup):
    enabled: bool = True
    path: str = "/docs"
    title: str = "SwiftAPI"
    try_it_out: bool = True
    require_auth: bool = False
    theme: str = "auto"


class FeatureSettings(ConfigGroup):
    features: dict[str, bool] = Field(default_factory=dict)

    def is_on(self, name: str, default: bool = False) -> bool:
        return self.features.get(name, default)


class Settings(BaseSettings):
    """全项目唯一配置对象。构造成功即代表"配置可用"。"""

    model_config = SettingsConfigDict(
        env_prefix="SWIFTAPI__",
        env_nested_delimiter="__",
        env_file=(".env",),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="forbid",
        frozen=True,
        validate_default=True,
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """优先级：显式传参 > 环境变量 > .env > 用户 settings 模块 > 代码默认值。

        与 Django 的差别：Django 里 settings 模块是唯一来源；这里允许环境变量覆盖它，
        以便同一份 settings 模块在 dev/staging/prod 复用（12-Factor）。
        """
        return (
            init_settings,
            env_settings,
            dotenv_settings,
            ModuleSettingsSource(settings_cls),
            file_secret_settings,
        )

    app: AppSettings = Field(default_factory=AppSettings)
    server: ServerSettings = Field(default_factory=ServerSettings)
    database: DatabaseSettings = Field(default_factory=DatabaseSettings)
    tenant: TenantSettings = Field(default_factory=TenantSettings)
    cache: CacheSettings = Field(default_factory=CacheSettings)
    messaging: MessagingSettings = Field(default_factory=MessagingSettings)
    document: DocumentSettings = Field(default_factory=DocumentSettings)
    security: SecuritySettings = Field(default_factory=SecuritySettings)
    observability: ObservabilitySettings = Field(default_factory=ObservabilitySettings)
    admin: AdminSettings = Field(default_factory=AdminSettings)
    outbound: OutboundSettings = Field(default_factory=OutboundSettings)
    uploads: UploadSettings = Field(default_factory=UploadSettings)
    docs: DocsSettings = Field(default_factory=DocsSettings)
    features: FeatureSettings = Field(default_factory=FeatureSettings)

    @property
    def is_prod(self) -> bool:
        return self.app.env is Env.PROD

    @model_validator(mode="after")
    def _validate_combinations(self) -> Self:
        problems = [
            *self._check_database(),
            *self._check_cache(),
            *self._check_messaging(),
            *self._check_security(),
            *self._check_tenant(),
            *self._check_ops(),
        ]
        if problems:
            raise ValueError("配置组合非法：\n" + "\n".join(f"  - {p}" for p in problems))
        return self

    def _check_database(self) -> list[str]:
        problems: list[str] = []
        if self.database.dialect == "sqlite":
            if self.is_prod and not self.database.allow_sqlite_in_prod:
                problems.append(
                    "生产环境禁止 SQLite（单写者、1000 RPS 实测超时）；"
                    "请改用 PostgreSQL/MySQL，或显式 database.allow_sqlite_in_prod=true"
                )
            if self.server.workers != 1:
                problems.append(
                    "SQLite 为单写者，SWIFTAPI__SERVER__WORKERS 必须为 1（架构文档 §16.7）"
                )
            if self.database.read_replica_urls:
                problems.append("SQLite 不支持只读副本，请清空 read_replica_urls")
        total_conns = (self.database.pool_size + self.database.max_overflow) * self.server.workers
        if total_conns > self.database.max_connections:
            problems.append(
                f"连接数超限：workers×pool={total_conns} > "
                f"max_connections={self.database.max_connections}（架构文档 §25.2）"
            )
        if self.server.request_timeout_s <= self.database.statement_timeout_ms / 1000:
            problems.append(
                "超时预算必须递减：request_timeout_s 必须大于 statement_timeout_ms（§11.1）"
            )
        return problems

    def _check_cache(self) -> list[str]:
        if not self.cache.enabled:
            return []
        problems: list[str] = []
        if self.cache.backend is CacheBackend.REDIS and self.cache.url is None:
            problems.append("cache.backend=redis 时必须提供 cache.url")
        if self.cache.backend is CacheBackend.MONGODB and self.document.uri is None:
            problems.append("cache.backend=mongodb 时必须提供 document.uri")
        if self.cache.backend is CacheBackend.MEMORY and self.is_prod:
            problems.append("生产环境禁止进程内缓存（多副本不一致），请改用 redis/mongodb")
        return problems

    def _check_messaging(self) -> list[str]:
        if not self.messaging.enabled:
            return []
        problems: list[str] = []
        if self.messaging.backend is MessagingBackend.RABBITMQ and self.messaging.url is None:
            problems.append("messaging.backend=rabbitmq 时必须提供 url")
        if self.messaging.backend is MessagingBackend.REDIS_STREAMS and (
            self.messaging.url is None and self.cache.url is None
        ):
            problems.append("messaging.backend=redis_streams 时必须提供 messaging.url 或 cache.url")
        if self.messaging.backend is MessagingBackend.INPROCESS and self.is_prod:
            problems.append("生产环境禁止进程内消息总线（多副本收不到事件）")
        return problems

    def _check_security(self) -> list[str]:
        problems: list[str] = []
        if (
            self.security.jwt_algorithm is JwtAlgorithm.HS256
            and self.is_prod
            and not self.security.allow_insecure
        ):
            problems.append("生产环境禁止 HS256，请使用 RS256（或显式 allow_insecure=true）")
        if self.is_prod and "*" in self.security.cors_allow_origins:
            problems.append("生产环境 CORS 不得为 *，请配置白名单")
        return problems

    def _check_tenant(self) -> list[str]:
        if not self.tenant.enabled:
            return []
        problems: list[str] = []
        if (
            self.tenant.pool_size_per_tenant * self.tenant.max_pools
            > self.database.max_connections
        ):
            problems.append(
                "租户连接池总量超出数据库上限：pool_size_per_tenant × max_pools "
                "> database.max_connections（架构文档 §17.8）"
            )
        if (
            TenantResolver.SUBDOMAIN in self.tenant.resolver
            and self.tenant.root_domain is None
        ):
            problems.append("tenant.resolver 含 subdomain 时必须配置 tenant.root_domain")
        if self.tenant.strategy is TenantStrategy.SCHEMA and self.database.dialect != "postgresql":
            problems.append("schema 级租户隔离只支持 PostgreSQL（其它方言请用 database 级）")
        if self.tenant.strategy is TenantStrategy.HYBRID:
            problems.append("hybrid 租户策略尚未实现（row / schema / database 已实现）")
        if (
            self.tenant.strategy is TenantStrategy.DATABASE
            and self.tenant.database_url_template is None
        ):
            problems.append(
                "database 级租户隔离必须配置 tenant.database_url_template（用 {tenant} 占位）"
            )
        if (
            self.is_prod
            and self.tenant.trust_header
            and not self.tenant.allow_trust_header_in_prod
        ):
            problems.append(
                "生产环境禁止 tenant.trust_header=true（任意调用方可用请求头切租户）；"
                "确认网关会剥离客户端头后，显式设置 "
                "tenant.allow_trust_header_in_prod=true"
            )
        return problems

    def _check_ops(self) -> list[str]:
        problems: list[str] = []
        if self.observability.otel_enabled:
            problems.append(
                "observability.otel_enabled 尚未实现：当前只提供 trace_id 贯穿与结构化日志，"
                "OTel 导出在路线图中"
            )
        if self.admin.enabled and self.is_prod and not self.admin.ip_allowlist:
            problems.append("生产环境启用管理后台必须配置 admin.ip_allowlist（架构文档 §22.9）")
        if self.docs.enabled and self.is_prod and not self.docs.require_auth:
            problems.append("生产环境开启文档页必须 docs.require_auth=true（或 docs.enabled=false）")
        return problems

    def redacted_summary(self) -> dict[str, Any]:
        """启动摘要：只输出生效组合与指纹，绝不输出密钥明文。"""

        return {
            "app": {"name": self.app.name, "env": self.app.env.value, "debug": self.app.debug},
            "server": {"workers": self.server.workers, "port": self.server.port},
            "database": {
                "dialect": self.database.dialect,
                "driver": self.database.driver,
                "pool": {"size": self.database.pool_size, "workers": self.server.workers},
                "replica": len(self.database.read_replica_urls),
                "host": _safe_host(self.database.url),
            },
            "tenant": {
                "enabled": self.tenant.enabled,
                "strategy": self.tenant.strategy.value,
                "resolver": [r.value for r in self.tenant.resolver],
            },
            "cache": {
                "enabled": self.cache.enabled,
                "backend": self.cache.backend.value,
                "ttl": self.cache.default_ttl_s,
            },
            "messaging": {
                "enabled": self.messaging.enabled,
                "backend": self.messaging.backend.value,
                "outbox_relay": self.messaging.outbox_relay_enabled,
            },
            "document": {"enabled": self.document.enabled, "database": self.document.database},
            "rate_limit": {
                "enabled": self.security.rate_limit.enabled,
                "backend": self.security.rate_limit.backend.value,
                "ip_rps": self.security.rate_limit.ip_rps,
            },
            "admin": {"enabled": self.admin.enabled, "path": self.admin.path},
            "docs": {"enabled": self.docs.enabled, "path": self.docs.path},
            "jwt": {
                "alg": self.security.jwt_algorithm.value,
                "key_fingerprint": _fingerprint(self.security.jwt_public_key),
            },
        }


class SettingsError(Exception):
    """配置校验失败：message 已是面向人的可读清单。"""


def _fingerprint(secret: SecretStr | None) -> str | None:
    if secret is None:
        return None
    return hashlib.sha256(secret.get_secret_value().encode()).hexdigest()[:8]


def _safe_host(url: SecretStr) -> str:
    """只暴露 host:port，绝不带出用户名密码。"""
    raw = url.get_secret_value()
    try:
        parts = urlsplit(raw)
    except ValueError:
        return "<invalid>"
    if not parts.hostname:
        return "<local>"
    return f"{parts.hostname}:{parts.port}" if parts.port else parts.hostname


def format_validation_error(exc: ValidationError) -> str:
    lines: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(x) for x in err.get("loc", ()))
        lines.append(f"  - {loc}: {err.get('msg', 'invalid value')}")
    return "配置校验失败：\n" + "\n".join(lines)


def _extract_settings(obj: Any, module_path: str) -> dict[str, Any]:
    """把用户模块里的配置声明统一成嵌套 dict。"""
    if isinstance(obj, dict):
        return {str(key): value for key, value in obj.items()}
    if isinstance(obj, type):
        data: dict[str, Any] = {}
        for name in dir(obj):
            if name.startswith("_"):
                continue
            value = getattr(obj, name)
            if callable(value):
                continue
            data[name] = value
        return data
    if callable(obj):
        result = obj()
        if isinstance(result, dict):
            return {str(key): value for key, value in result.items()}
    raise SettingsError(
        f"settings 模块 {module_path!r} 里的配置必须是 dict 或类，得到 {type(obj).__name__}"
    )


def _import_settings_module(module_path: str) -> Any:
    """导入 settings 模块；允许在项目根目录用 `<包名>.conf.settings`。

    生成的项目结构是 `<parent>/<package>/conf/settings.py`，包目录的**父级**
    才是导入根。不补这一步时，`cd 项目 && swiftapi check -s mall.conf.settings`
    会报 ModuleNotFoundError（脚手架 README 正是这么写的）。
    """
    try:
        return importlib.import_module(module_path)
    except ImportError as exc:
        top = module_path.split(".", 1)[0]
        for candidate in (Path.cwd(), Path.cwd().parent):
            if (candidate / top / "__init__.py").is_file():
                root = str(candidate)
                if root not in sys.path:
                    sys.path.insert(0, root)
                try:
                    return importlib.import_module(module_path)
                except ImportError:
                    break
        raise SettingsError(
            f"无法导入 settings 模块 {module_path!r}：{exc}。"
            f"请检查 PYTHONPATH，或设置 {SETTINGS_MODULE_ENV} 为可导入的模块路径"
        ) from exc


def _load_settings_module(module_path: str) -> dict[str, Any]:
    module = _import_settings_module(module_path)

    for attribute in ("settings", "SETTINGS", "Settings"):
        candidate = getattr(module, attribute, None)
        if candidate is not None:
            return _extract_settings(candidate, module_path)

    raise SettingsError(
        f"settings 模块 {module_path!r} 需要提供 `settings` dict、`SETTINGS` dict "
        "或 `Settings` 类之一"
    )


class ModuleSettingsSource(PydanticBaseSettingsSource):
    """用户自定义 settings 模块（Django 风格）。

    用法：
        # myproject/settings.py
        settings = {
            "app": {"name": "orders", "env": "prod"},
            "database": {"url": "postgresql+asyncpg://..."},
            "cache": {"enabled": True, "backend": "redis", "url": "redis://..."},
        }

        $ SWIFTAPI_SETTINGS_MODULE=myproject.settings swiftapi check
    """

    def __init__(self, settings_cls: type[BaseSettings]) -> None:
        super().__init__(settings_cls)

    def get_field_value(self, field: Any, field_name: str) -> tuple[Any, str, bool]:
        return None, field_name, False

    def __call__(self) -> dict[str, Any]:
        module_path = _active_module or os.environ.get(SETTINGS_MODULE_ENV)
        if not module_path:
            return {}
        return _load_settings_module(module_path)


def discover_settings_module(start: Path | None = None) -> tuple[str, Path] | None:
    """向上查找项目根（含 settings 模块且自身是包），返回 (模块路径, 项目根)。

    支持三种布局：
    - `core/settings.py`（当前脚手架：new project / startproject）；
    - `conf/settings.py`（0.1.x 的 Django 风格骨架）；
    - `settings.py` + `app.py`（0.1.x 的平铺示例）。

    有了它，在项目根目录直接跑 `swiftapi db upgrade` 不用再写 `-s`。
    """
    current = (start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        if not (candidate / "__init__.py").is_file():
            continue
        # 当前布局：<pkg>/core/settings.py
        if (candidate / "core" / "settings.py").is_file():
            return f"{candidate.name}.core.settings", candidate
        # Django 布局（0.1.x startproject）：<pkg>/conf/settings.py
        if (candidate / "conf" / "settings.py").is_file():
            return f"{candidate.name}.conf.settings", candidate
        # 平铺布局（0.1.x new project）：<pkg>/settings.py + <pkg>/app.py
        if (candidate / "settings.py").is_file() and (candidate / "app.py").is_file():
            return f"{candidate.name}.settings", candidate
    return None


def load_settings(settings_module: str | None = None, **overrides: Any) -> Settings:
    """加载配置：用户模块 + 环境变量 + 显式覆盖。

    未显式指定模块时，自动发现当前目录所属项目的 `conf/settings.py`。
    失败时抛 SettingsError（由 app factory / CLI 决定如何退出）。
    """
    global _active_module
    previous = _active_module
    auto_discovered = False
    env_module = os.environ.get("SWIFTAPI_SETTINGS_MODULE")
    if settings_module is None and not env_module:
        found = discover_settings_module()
        if found is not None:
            module, root = found
            parent = str(root.parent)
            if parent not in sys.path:
                sys.path.insert(0, parent)
            settings_module = module
            auto_discovered = True
    if settings_module:
        _active_module = settings_module
    source: dict[str, Any] = {
        "module": settings_module or env_module or None,
        "discovered": auto_discovered,
        "from_env": bool(env_module) and not auto_discovered,
        "cwd": str(Path.cwd()),
    }
    try:
        result = Settings(**overrides)
    except ValidationError as exc:
        raise SettingsError(format_validation_error(exc)) from exc
    finally:
        _active_module = previous
    source["database"] = describe_database(result)
    _last_source.clear()
    _last_source.update(source)
    return result
