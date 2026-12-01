"""UUIDType：接受 str、拒绝非法值并给出可读错误、暴露 python_type。"""

from __future__ import annotations

import uuid

import pytest

from swiftapi.core.db.types import UUIDType


def test_python_type_is_uuid() -> None:
    assert UUIDType().python_type is uuid.UUID


def test_binds_str_to_uuid() -> None:
    raw = "6f1c1c1e-7f0e-4b8b-9a4e-3d2c1b0a9f8e"
    bound = UUIDType().process_bind_param(raw, None)
    assert isinstance(bound, uuid.UUID)
    assert str(bound) == raw


def test_binds_uuid_passthrough() -> None:
    value = uuid.uuid4()
    assert UUIDType().process_bind_param(value, None) is value


def test_invalid_str_raises_readable_error() -> None:
    with pytest.raises(ValueError, match="非法 UUID 字符串"):
        UUIDType().process_bind_param("not-a-uuid", None)
