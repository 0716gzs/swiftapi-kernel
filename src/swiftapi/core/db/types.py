"""方言感知的列类型（架构文档 §16.4）。

业务模型只声明抽象类型，具体 DDL 由 SQLAlchemy 的方言 compiler 决定：
- `UUIDType`  → PG `uuid` / MySQL `BINARY(16)` / SQLite `CHAR(32)`
- `JSONType`  → PG `jsonb` / MySQL `json` / SQLite `TEXT`(json1)
- `TZDateTime`→ PG `timestamptz` / MySQL `DATETIME(6)` / SQLite `TEXT`
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, Numeric, String, Text, Uuid
from sqlalchemy.engine import Dialect
from sqlalchemy.types import TypeDecorator, TypeEngine

# 主键统一 UUIDv7（应用侧生成，时间有序），SQLAlchemy 的 Uuid 会按方言选原生/二进制/字符串
UUIDType: TypeEngine[Any] = Uuid(as_uuid=True)

# JSON：PG 上是 jsonb，MySQL 是 json，SQLite 落到 TEXT
JSONType: TypeEngine[Any] = JSON()

class UTCDateTime(TypeDecorator[datetime]):
    """统一 UTC：写入时归一化，读出时补回 tzinfo。

    MySQL/SQLite 的 DATETIME 不保存时区，直接写 aware 值会被驱动按本地时间落库，
    导致 `next_retry_at <= now` 这类比较偏移 8 小时（真实踩过的坑）。
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        normalized = value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)
        # PG 有 timestamptz；MySQL/SQLite 只是 DATETIME，落库前去掉 tzinfo
        return normalized if dialect.name == "postgresql" else normalized.replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value


# 带时区的时间：统一以 UTC 写入（方言差异由 TypeDecorator 抹平）
TZDateTime: TypeEngine[Any] = UTCDateTime()

BigIntType: TypeEngine[Any] = BigInteger()
BoolType: TypeEngine[Any] = Boolean()


def ShortText(length: int) -> TypeEngine[Any]:
    """有长度上限的字符串。长度必须显式给出——避免 MySQL 行溢出与索引超限。"""
    if length <= 0:
        raise ValueError("ShortText 长度必须为正")
    return String(length)


def LongText() -> TypeEngine[Any]:
    """长文本：PG text / MySQL longtext / SQLite text。"""
    return Text()


def Money(precision: int = 18, scale: int = 2) -> TypeEngine[Any]:
    """金额：禁止用 float。"""
    if precision <= scale:
        raise ValueError("Money 精度必须大于小数位")
    return Numeric(precision, scale, asdecimal=True)
