"""统一 Settings 的行为契约（架构文档 §12）。"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from swiftapi.config.settings import (
    Env,
    Settings,
    SettingsError,
    load_settings,
)


def test_defaults_are_local_first() -> None:
    settings = Settings()
    assert settings.app.env is Env.DEV
    assert settings.database.dialect == "sqlite"
    assert settings.cache.enabled is False
    assert settings.tenant.enabled is False


def test_env_override_nested(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SWIFTAPI__APP__NAME", "orders")
    monkeypatch.setenv("SWIFTAPI__DATABASE__URL", "postgresql+asyncpg://u:p@db:5432/x")
    monkeypatch.setenv("SWIFTAPI__SERVER__WORKERS", "4")
    settings = Settings()
    assert settings.app.name == "orders"
    assert settings.database.dialect == "postgresql"
    assert settings.server.workers == 4


def test_dialect_from_scheme_only() -> None:
    settings = Settings(database={"url": "mysql+asyncmy://u:p@db:3306/x"})
    assert settings.database.dialect == "mysql"
    assert settings.database.driver == "asyncmy"


def test_unsupported_scheme_rejected() -> None:
    with pytest.raises(ValidationError) as exc:
        Settings(database={"url": "oracle://u:p@db/x"})
    assert "不支持的数据库 scheme" in str(exc.value)


def test_sqlite_forces_single_worker() -> None:
    with pytest.raises(ValidationError) as exc:
        Settings(server={"workers": 4})
    assert "SQLite 为单写者" in str(exc.value)


def test_redis_cache_requires_url() -> None:
    with pytest.raises(ValidationError) as exc:
        Settings(cache={"enabled": True, "backend": "redis"})
    assert "cache.url" in str(exc.value)


def test_production_forbids_sqlite_unless_explicit() -> None:
    with pytest.raises(ValidationError) as exc:
        Settings(app={"env": "prod"}, docs={"enabled": False})
    assert "SQLite" in str(exc.value)

    allowed = Settings(
        app={"env": "prod"},
        docs={"enabled": False},
        database={"allow_sqlite_in_prod": True},
    )
    assert allowed.database.allow_sqlite_in_prod is True


def test_production_forbids_memory_cache() -> None:
    with pytest.raises(ValidationError) as exc:
        Settings(app={"env": "prod"}, cache={"enabled": True, "backend": "memory"})
    assert "生产环境禁止进程内缓存" in str(exc.value)


def test_production_requires_docs_auth() -> None:
    with pytest.raises(ValidationError) as exc:
        Settings(app={"env": "prod"}, docs={"enabled": True})
    assert "docs.require_auth" in str(exc.value)


def test_production_requires_admin_allowlist() -> None:
    with pytest.raises(ValidationError) as exc:
        Settings(app={"env": "prod"}, admin={"enabled": True})
    assert "admin.ip_allowlist" in str(exc.value)


def test_unimplemented_otel_export_is_rejected() -> None:
    with pytest.raises(ValidationError) as exc:
        Settings(observability={"otel_enabled": True})
    assert "OTel" in str(exc.value)


def test_tenant_strategy_requires_supported_dialect_and_template() -> None:
    from swiftapi.config.settings import TenantStrategy

    with pytest.raises(ValidationError) as exc:
        Settings(tenant={"enabled": True, "strategy": "schema"})
    assert "PostgreSQL" in str(exc.value)

    with pytest.raises(ValidationError) as exc:
        Settings(tenant={"enabled": True, "strategy": "database"})
    assert "database_url_template" in str(exc.value)

    schema = Settings(
        database={"url": "postgresql+asyncpg://u:p@db:5432/app"},
        tenant={"enabled": True, "strategy": "schema"},
        docs={"enabled": False},
    )
    assert schema.tenant.strategy is TenantStrategy.SCHEMA

    database = Settings(
        tenant={
            "enabled": True,
            "strategy": "database",
            "database_url_template": "sqlite+aiosqlite:///./{tenant}.db",
        },
        docs={"enabled": False},
    )
    assert database.tenant.strategy is TenantStrategy.DATABASE


def test_production_forbids_trusting_tenant_header() -> None:
    with pytest.raises(ValidationError) as exc:
        Settings(
            app={"env": "prod"},
            docs={"enabled": False},
            tenant={"enabled": True, "trust_header": True},
        )
    assert "trust_header" in str(exc.value)

    allowed = Settings(
        app={"env": "prod"},
        docs={"enabled": False},
        database={"allow_sqlite_in_prod": True},
        tenant={
            "enabled": True,
            "trust_header": True,
            "allow_trust_header_in_prod": True,
        },
    )
    assert allowed.tenant.trust_header is True


def test_production_forbids_wildcard_cors() -> None:
    with pytest.raises(ValidationError) as exc:
        Settings(
            app={"env": "prod"},
            docs={"enabled": False},
            security={"cors_allow_origins": ["*"]},
        )
    assert "CORS" in str(exc.value)


def test_connection_budget_enforced() -> None:
    with pytest.raises(ValidationError) as exc:
        Settings(
            database={"url": "postgresql+asyncpg://u:p@db/x", "pool_size": 50},
            server={"workers": 4},
        )
    assert "连接数超限" in str(exc.value)


def test_timeout_budget_must_decrease() -> None:
    with pytest.raises(ValidationError) as exc:
        Settings(database={"statement_timeout_ms": 9000})
    assert "超时预算必须递减" in str(exc.value)


def test_frozen() -> None:
    settings = Settings()
    with pytest.raises(ValidationError):
        settings.app.name = "hacked"  # type: ignore[misc]


def test_summary_never_leaks_secrets() -> None:
    settings = Settings(
        security={
            "jwt_public_key": "PUBLIC-KEY-MATERIAL-1234567890",
            "jwt_private_key": "PRIVATE-KEY-MATERIAL-1234567890",
        },
        database={"url": "postgresql+asyncpg://user:secret@db.internal:5432/x"},
    )
    rendered = str(settings.redacted_summary())
    assert "PRIVATE-KEY-MATERIAL" not in rendered
    assert "secret" not in rendered
    assert "db.internal:5432" in rendered
    assert len(settings.redacted_summary()["jwt"]["key_fingerprint"]) == 8  # type: ignore[index]


def test_load_settings_wraps_error() -> None:
    with pytest.raises(SettingsError) as exc:
        load_settings(server={"workers": 3})
    assert "配置校验失败" in str(exc.value)
    assert "SQLite 为单写者" in str(exc.value)


def test_combinations_accumulate_messages() -> None:
    with pytest.raises(ValidationError) as exc:
        Settings(
            app={"env": "prod"},
            docs={"enabled": True},
            cache={"enabled": True, "backend": "memory"},
        )
    message = str(exc.value)
    assert "docs.require_auth" in message
    assert "生产环境禁止进程内缓存" in message
