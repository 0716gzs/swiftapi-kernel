"""验证码用例：进程内一次性算术验证码。

多副本部署要换成 Redis（`SETEX captcha:<id> <ttl> <answer>`），否则请求打到
另一个副本时校验必然失败。
"""

from __future__ import annotations

import secrets
import time

TTL_S = 120
MAX_ENTRIES = 1000

_ANSWERS: dict[str, tuple[str, float]] = {}


def _purge(now: float) -> None:
    expired = [key for key, (_, deadline) in _ANSWERS.items() if deadline < now]
    for key in expired:
        _ANSWERS.pop(key, None)
    while len(_ANSWERS) >= MAX_ENTRIES:
        _ANSWERS.pop(next(iter(_ANSWERS)), None)


def issue_captcha() -> tuple[str, str]:
    """返回 (captcha_id, 题面)。题面是小学算术，答案只留在服务端。"""
    now = time.monotonic()
    if len(_ANSWERS) >= MAX_ENTRIES or any(deadline < now for _, deadline in _ANSWERS.values()):
        _purge(now)
    left = secrets.randbelow(9) + 1
    right = secrets.randbelow(9) + 1
    captcha_id = secrets.token_urlsafe(12)
    _ANSWERS[captcha_id] = (str(left + right), now + TTL_S)
    return captcha_id, f"{left} + {right} = ?"


def verify_captcha(captcha_id: str, code: str) -> bool:
    """一次性消费：无论对错都删除，避免被暴力枚举。"""
    item = _ANSWERS.pop(captcha_id, None)
    if item is None:
        return False
    answer, deadline = item
    if time.monotonic() > deadline:
        return False
    return secrets.compare_digest(answer, code.strip())
