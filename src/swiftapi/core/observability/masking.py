"""日志脱敏：字段名优先，正则兜底。

原则：**宁可多脱敏，不可漏**。日志一旦落盘，就等于数据外泄。
"""

from __future__ import annotations

import re
from typing import Any

SENSITIVE_KEYS = frozenset(
    {
        "password",
        "passwd",
        "pwd",
        "secret",
        "token",
        "access_token",
        "refresh_token",
        "authorization",
        "api_key",
        "apikey",
        "private_key",
        "id_card",
        "idcard",
        "bank_card",
        "card_no",
        "cvv",
        "phone",
        "mobile",
        "email",
    }
)

_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b1[3-9]\d{9}\b"), "1**********"),  # 中国大陆手机号
    (re.compile(r"\b\d{17}[\dXx]\b"), "******************"),  # 18 位身份证
    (re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"), "***@***"),  # 邮箱
    (re.compile(r"\bBearer\s+[A-Za-z0-9._\-]+", re.I), "Bearer ***"),  # token
    (re.compile(r"\b\d{16,19}\b"), "****"),  # 银行卡号
)

MASK = "***"


def mask_text(value: str) -> str:
    for pattern, replacement in _PATTERNS:
        value = pattern.sub(replacement, value)
    return value


def mask_value(
    value: Any,
    *,
    depth: int = 0,
    extra_keys: frozenset[str] = frozenset(),
) -> Any:
    """递归脱敏：dict 看 key（内置 + 业务自定义），list 逐项，str 走正则。"""
    if depth > 8:  # 防御深层嵌套
        return "***"
    if isinstance(value, dict):
        sensitive = SENSITIVE_KEYS | extra_keys
        return {
            key: (MASK if str(key).lower() in sensitive else mask_value(item, depth=depth + 1, extra_keys=extra_keys))
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [mask_value(item, depth=depth + 1, extra_keys=extra_keys) for item in value]
    if isinstance(value, str):
        return mask_text(value)
    return value


__all__ = ["MASK", "SENSITIVE_KEYS", "mask_text", "mask_value"]
