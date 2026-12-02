"""后台账号：口令哈希、角色、登录与锁定（架构文档 §22.9）。

设计取舍：
- 口令用标准库 `scrypt`，不引第三方依赖；编码串自带参数，换参数不需要迁移；
- 角色只有三种，权限沿用 `Principal` 的权限模型（与 API 同一套判定）；
- 账号状态、失败次数、锁定时间都落库，多进程/重启后仍然有效。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from swiftapi.core.security.principal import register_role
from swiftapi.db import BaseModel, ShortText, TimestampMixin, TZDateTime, UUIDType

# scrypt 参数：N=2^14 在 2026 年的服务器上约 40~60ms，足够挡住离线爆破
_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32
_PASSWORD_MIN = 8
_PASSWORD_MAX = 128


class AdminRole(StrEnum):
    ADMIN = "admin"
    OPERATOR = "admin_operator"
    VIEWER = "admin_viewer"

    @property
    def label(self) -> str:
        return {
            AdminRole.ADMIN: "管理员",
            AdminRole.OPERATOR: "运营",
            AdminRole.VIEWER: "只读",
        }[self]

    @property
    def permissions(self) -> frozenset[str]:
        return _ROLE_PERMISSIONS[self]


_ROLE_PERMISSIONS: dict[AdminRole, frozenset[str]] = {
    AdminRole.ADMIN: frozenset(
        {
            "admin:view",
            "admin:create",
            "admin:edit",
            "admin:export",
            "admin:manage",
            "admin:dangerous",
        }
    ),
    AdminRole.OPERATOR: frozenset({"admin:view", "admin:create", "admin:edit", "admin:export"}),
    AdminRole.VIEWER: frozenset({"admin:view"}),
}

# 与 API 的角色体系共用一张表：这里注册后台专用角色（进程内一次）
for _role in (AdminRole.OPERATOR, AdminRole.VIEWER):
    register_role(_role.value, _ROLE_PERMISSIONS[_role])


class AdminStatus(StrEnum):
    ACTIVE = "active"
    DISABLED = "disabled"


class AdminUser(BaseModel, TimestampMixin):
    """后台账号。平台级表：跨租户，`tenant_slug` 只做登录后的租户归属。"""

    __tablename__ = "admin_user"
    __module_schema__ = "platform"

    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True, default=uuid4)
    username: Mapped[str] = mapped_column(ShortText(64), unique=True, index=True)
    email: Mapped[str | None] = mapped_column(ShortText(128), unique=True, index=True, nullable=True)
    password_hash: Mapped[str] = mapped_column(ShortText(255))
    role: Mapped[str] = mapped_column(ShortText(32), default=AdminRole.ADMIN.value)
    status: Mapped[str] = mapped_column(ShortText(16), default=AdminStatus.ACTIVE.value, index=True)
    tenant_slug: Mapped[str | None] = mapped_column(ShortText(64), nullable=True, default=None)
    last_login_at: Mapped[datetime | None] = mapped_column(TZDateTime, nullable=True, default=None)
    failed_attempts: Mapped[int] = mapped_column(default=0)
    locked_until: Mapped[datetime | None] = mapped_column(TZDateTime, nullable=True, default=None)
    # 会话代次：改密/停用 +1，已签发的 Cookie 立即失效
    session_epoch: Mapped[int] = mapped_column(default=0)

    @property
    def role_enum(self) -> AdminRole:
        try:
            return AdminRole(self.role)
        except ValueError:
            return AdminRole.VIEWER

    @property
    def is_active(self) -> bool:
        return self.status == AdminStatus.ACTIVE.value

    def is_locked(self, now: datetime | None = None) -> bool:
        moment = now or datetime.now(UTC)
        return self.locked_until is not None and self.locked_until > moment


# ---------------- 口令 ----------------


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _b64decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def hash_password(password: str) -> str:
    """`scrypt$N$r$p$salt$hash`：参数随密文走，未来调参不影响老账号。"""
    if not isinstance(password, str) or not password:
        raise ValueError("口令不能为空")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${_b64encode(salt)}${_b64encode(digest)}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        scheme, n, r, p, salt, expected = encoded.split("$")
        if scheme != "scrypt":
            return False
        digest = hashlib.scrypt(
            (password or "").encode("utf-8"),
            salt=_b64decode(salt),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(_b64decode(expected)),
        )
        return hmac.compare_digest(digest, _b64decode(expected))
    except (ValueError, TypeError):
        return False


# 未知账号也跑一次同成本校验，避免用响应时间枚举用户名
_DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


def validate_password(password: str) -> str | None:
    if len(password) < _PASSWORD_MIN:
        return f"口令至少 {_PASSWORD_MIN} 位"
    if len(password) > _PASSWORD_MAX:
        return f"口令最长 {_PASSWORD_MAX} 位"
    return None


# ---------------- 账号操作 ----------------


def normalize_username(username: str) -> str:
    return (username or "").strip()


def normalize_email(email: str) -> str:
    """邮箱统一小写去空格：唯一性判定不能区分大小写。"""
    return (email or "").strip().lower()


@dataclass(frozen=True, slots=True)
class AuthResult:
    user: AdminUser | None = None
    error: str | None = None  # invalid / locked / disabled

    @property
    def ok(self) -> bool:
        return self.user is not None


async def get_user_by_username(session: AsyncSession, username: str) -> AdminUser | None:
    stmt = select(AdminUser).where(AdminUser.username == normalize_username(username))
    return (await session.execute(stmt)).scalar_one_or_none()


async def get_user_by_email(session: AsyncSession, email: str) -> AdminUser | None:
    normalized = normalize_email(email)
    if not normalized:
        return None
    stmt = select(AdminUser).where(AdminUser.email == normalized)
    return (await session.execute(stmt)).scalar_one_or_none()


async def authenticate(
    session: AsyncSession,
    username: str,
    password: str,
    *,
    max_attempts: int = 5,
    lockout_s: int = 900,
    now: datetime | None = None,
) -> AuthResult:
    """校验口令并维护失败计数。

    失败原因对外只回 "invalid"，锁定单独回 "locked"（提示等待，不暴露是否存在）。
    """
    moment = now or datetime.now(UTC)
    user = await get_user_by_username(session, username)
    if user is None:
        verify_password(password, _DUMMY_HASH)
        return AuthResult(error="invalid")

    if user.is_locked(moment):
        return AuthResult(error="locked")
    if not user.is_active:
        return AuthResult(error="disabled")

    if not verify_password(password, user.password_hash):
        user.failed_attempts = int(user.failed_attempts or 0) + 1
        if lockout_s > 0 and user.failed_attempts >= max_attempts:
            user.locked_until = moment + timedelta(seconds=lockout_s)
            user.failed_attempts = 0
        await session.flush()
        return AuthResult(error="locked" if user.locked_until else "invalid")

    user.failed_attempts = 0
    user.locked_until = None
    user.last_login_at = moment
    await session.flush()
    return AuthResult(user=user)


class LoginThrottle(BaseModel):
    """按来源 IP 的登录节流（IP 只存哈希，不落原文）。"""

    __tablename__ = "admin_login_throttle"
    __module_schema__ = "platform"

    ip_hash: Mapped[str] = mapped_column(ShortText(64), primary_key=True)
    window_started: Mapped[datetime] = mapped_column(TZDateTime)
    attempts: Mapped[int] = mapped_column(default=0)
    blocked_until: Mapped[datetime | None] = mapped_column(TZDateTime, nullable=True, default=None)


def hash_ip(ip: str, secret: str) -> str:
    return hashlib.sha256(f"{secret}:{ip}".encode()).hexdigest()[:32]


async def check_ip_throttle(
    session: AsyncSession,
    *,
    ip_hash: str,
    max_attempts: int,
    window_s: int,
    block_s: int,
    now: datetime | None = None,
) -> bool:
    """返回 True 表示放行；False 表示该 IP 已被封禁（不再校验口令）。"""
    moment = now or datetime.now(UTC)
    row = await session.get(LoginThrottle, ip_hash)
    if row is None:
        return True
    if row.blocked_until is not None and row.blocked_until > moment:
        return False
    if (moment - row.window_started).total_seconds() > window_s:
        row.window_started = moment
        row.attempts = 0
        row.blocked_until = None
        await session.flush()
    return row.attempts < max_attempts


async def note_login_failure(
    session: AsyncSession,
    *,
    ip_hash: str,
    max_attempts: int,
    window_s: int,
    block_s: int,
    now: datetime | None = None,
) -> None:
    moment = now or datetime.now(UTC)
    row = await session.get(LoginThrottle, ip_hash)
    if row is None:
        row = LoginThrottle(ip_hash=ip_hash, window_started=moment, attempts=0)
        session.add(row)
    elif (moment - row.window_started).total_seconds() > window_s:
        row.window_started = moment
        row.attempts = 0
        row.blocked_until = None
    row.attempts = int(row.attempts or 0) + 1
    if block_s > 0 and row.attempts >= max_attempts:
        row.blocked_until = moment + timedelta(seconds=block_s)
    await session.flush()


async def get_ip_attempts(session: AsyncSession, *, ip_hash: str) -> int:
    row = await session.get(LoginThrottle, ip_hash)
    return int(row.attempts) if row is not None else 0


async def prune_login_throttle(
    session: AsyncSession,
    *,
    older_than_s: int = 86_400,
    dry_run: bool = False,
    now: datetime | None = None,
) -> int:
    """删除长期未活动的节流行（封禁已结束且窗口早于 `older_than_s`）。"""
    moment = now or datetime.now(UTC)
    cutoff = moment - timedelta(seconds=older_than_s)
    rows = list((await session.execute(select(LoginThrottle))).scalars())
    removed = 0
    for row in rows:
        blocked = row.blocked_until is not None and row.blocked_until > moment
        if not blocked and row.window_started < cutoff:
            if not dry_run:
                await session.delete(row)
            removed += 1
    await session.flush()
    return removed


async def reset_login_throttle(session: AsyncSession, *, ip_hash: str) -> None:
    row = await session.get(LoginThrottle, ip_hash)
    if row is not None:
        row.attempts = 0
        row.blocked_until = None
        await session.flush()


async def create_user(
    session: AsyncSession,
    *,
    username: str,
    password: str,
    role: AdminRole = AdminRole.ADMIN,
    tenant_slug: str | None = None,
    email: str | None = None,
) -> AdminUser:
    name = normalize_username(username)
    if not name:
        raise ValueError("用户名不能为空")
    if len(name) > 64:
        raise ValueError("用户名最长 64 位")
    problem = validate_password(password)
    if problem:
        raise ValueError(problem)
    if await get_user_by_username(session, name) is not None:
        raise ValueError(f"用户名已存在: {name}")
    address = normalize_email(email or "") or None
    if address is not None and await get_user_by_email(session, address) is not None:
        raise ValueError(f"邮箱已被绑定: {address}")

    user = AdminUser(
        id=uuid4(),
        username=name,
        email=address,
        password_hash=hash_password(password),
        role=AdminRole(role).value,
        status=AdminStatus.ACTIVE.value,
        tenant_slug=tenant_slug or None,
    )
    session.add(user)
    await session.flush()
    return user


async def set_password(session: AsyncSession, user: AdminUser, password: str) -> None:
    problem = validate_password(password)
    if problem:
        raise ValueError(problem)
    user.password_hash = hash_password(password)
    user.failed_attempts = 0
    user.locked_until = None
    user.session_epoch = int(user.session_epoch or 0) + 1
    await session.flush()


__all__ = [
    "AdminRole",
    "AdminStatus",
    "AdminUser",
    "AuthResult",
    "authenticate",
    "create_user",
    "get_user_by_email",
    "get_user_by_username",
    "hash_password",
    "normalize_email",
    "normalize_username",
    "set_password",
    "validate_password",
    "verify_password",
]
