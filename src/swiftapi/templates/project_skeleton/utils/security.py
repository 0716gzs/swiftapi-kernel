"""口令哈希（PBKDF2-HMAC-SHA256）：自带实现，不引第三方依赖。

生产更推荐 argon2id（`pip install argon2-cffi` 后替换本文件即可），
调用方只依赖 `hash_password` / `verify_password` 两个函数。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

ALGORITHM = "pbkdf2_sha256"
ITERATIONS = 260_000


def hash_password(password: str, *, iterations: int = ITERATIONS) -> str:
    """返回 `pbkdf2_sha256$迭代次数$盐$摘要`（盐与摘要都是 base64）。"""
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return "$".join(
        (
            ALGORITHM,
            str(iterations),
            base64.b64encode(salt).decode("ascii"),
            base64.b64encode(digest).decode("ascii"),
        )
    )


def verify_password(password: str, encoded: str) -> bool:
    """常量时间比对；格式非法直接返回 False（不要把解析异常抛给调用方）。"""
    try:
        algorithm, raw_iterations, salt_b64, digest_b64 = encoded.split("$")
        if algorithm != ALGORITHM:
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(digest_b64)
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, int(raw_iterations))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)
