"""日志脱敏：敏感 key 优先，正则兜底。"""

from __future__ import annotations

from swiftapi.core.observability.masking import MASK, mask_text, mask_value


def test_sensitive_keys_masked() -> None:
    payload = {"email": "a@b.com", "password": "p@ss", "nested": {"token": "abc", "ok": 1}}
    masked = mask_value(payload)
    assert masked["email"] == MASK
    assert masked["password"] == MASK
    assert masked["nested"]["token"] == MASK
    assert masked["nested"]["ok"] == 1


def test_regex_masks_phone_id_email() -> None:
    text = "电话 13812345678，身份证 11010519491231002X，邮箱 foo@bar.com"
    masked = mask_text(text)
    assert "13812345678" not in masked
    assert "11010519491231002X" not in masked
    assert "foo@bar.com" not in masked


def test_bearer_token_masked() -> None:
    assert "Bearer ***" in mask_text("Authorization: Bearer eyJhbGciOi.abc.def")


def test_lists_and_depth() -> None:
    masked = mask_value({"items": [{"password": "x"}, "13800000000"]})
    assert masked["items"][0]["password"] == MASK
    assert "13800000000" not in str(masked["items"][1])

    deep = current = {}
    for _ in range(12):
        current["child"] = {}
        current = current["child"]
    current["password"] = "x"
    assert mask_value(deep) is not None  # 深层不炸


def test_extra_keys_are_masked() -> None:
    """业务字段（如 bankAccount / 身份证号）可通过配置补充。"""
    payload = {"bankAccount": "6222021234567890", "身份证号": "11010519491231002X", "ok": 1}
    masked = mask_value(payload, extra_keys=frozenset({"bankaccount", "身份证号"}))
    assert masked["bankAccount"] == MASK
    assert masked["身份证号"] == MASK
    assert masked["ok"] == 1


def test_extra_keys_are_case_insensitive() -> None:
    masked = mask_value({"BankAccount": "x"}, extra_keys=frozenset({"bankaccount"}))
    assert masked["BankAccount"] == MASK
