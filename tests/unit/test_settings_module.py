"""Django 风格 settings 模块：优先级与错误处理（架构文档 §12.3）。"""

from __future__ import annotations

import sys
import uuid

import pytest

from swiftapi.config.settings import SettingsError, load_settings


def _write_module(tmp_path, body: str):
    name = f"swiftapi_test_settings_{uuid.uuid4().hex[:8]}"
    (tmp_path / f"{name}.py").write_text(body, encoding="utf-8")
    sys.path.insert(0, str(tmp_path))
    return name


@pytest.fixture(autouse=True)
def _cleanup(tmp_path, monkeypatch):
    yield
    if str(tmp_path) in sys.path:
        sys.path.remove(str(tmp_path))


def test_module_dict_applied(tmp_path) -> None:
    name = _write_module(
        tmp_path,
        'settings = {"app": {"name": "orders"}, "server": {"port": 9001}}',
    )
    settings = load_settings(name)
    assert settings.app.name == "orders"
    assert settings.server.port == 9001


def test_module_class_applied(tmp_path) -> None:
    name = _write_module(
        tmp_path,
        """
class Settings:
    app = {"name": "billing"}
    cache = {"enabled": True, "backend": "memory"}
""",
    )
    settings = load_settings(name)
    assert settings.app.name == "billing"
    assert settings.cache.enabled is True


def test_env_overrides_module(tmp_path, monkeypatch) -> None:
    name = _write_module(tmp_path, 'settings = {"server": {"port": 9001}}')
    monkeypatch.setenv("SWIFTAPI__SERVER__PORT", "9100")
    assert load_settings(name).server.port == 9100


def test_explicit_overrides_env(tmp_path, monkeypatch) -> None:
    name = _write_module(tmp_path, 'settings = {"server": {"port": 9001}}')
    monkeypatch.setenv("SWIFTAPI__SERVER__PORT", "9100")
    assert load_settings(name, server={"port": 9200}).server.port == 9200


def test_missing_module_has_actionable_error() -> None:
    with pytest.raises(SettingsError) as exc:
        load_settings("definitely.not.a.module")
    assert "无法导入 settings 模块" in str(exc.value)


def test_module_without_declarations_rejected(tmp_path) -> None:
    name = _write_module(tmp_path, "VALUE = 1\n")
    with pytest.raises(SettingsError) as exc:
        load_settings(name)
    assert "需要提供" in str(exc.value)


def test_module_value_still_validated(tmp_path) -> None:
    name = _write_module(tmp_path, 'settings = {"server": {"workers": 8}}')
    with pytest.raises(SettingsError) as exc:
        load_settings(name)
    assert "SQLite 为单写者" in str(exc.value)
