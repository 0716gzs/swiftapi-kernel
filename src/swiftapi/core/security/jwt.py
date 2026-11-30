"""JWT 校验：RS256（生产）/ HS256（仅测试或 allow_insecure）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

import jwt

from swiftapi.config.settings import JwtAlgorithm, Settings
from swiftapi.core.errors.base import TokenExpired, Unauthenticated


@dataclass(frozen=True, slots=True)
class Claims:
    subject: UUID
    roles: frozenset[str] = field(default_factory=frozenset)
    tenant_slug: str | None = None
    tenant_slugs: frozenset[str] = field(default_factory=frozenset)
    expires_at: datetime | None = None


class JwtVerifier:
    def __init__(self, settings: Settings) -> None:
        self.algorithm = settings.security.jwt_algorithm
        self.issuer = settings.security.jwt_issuer
        self.audience = settings.security.jwt_audience
        self.leeway = settings.security.clock_skew_s
        self._key = self._resolve_key(settings)

    def _resolve_key(self, settings: Settings) -> str:
        security = settings.security
        if self.algorithm is JwtAlgorithm.HS256:
            secret = security.jwt_private_key or security.jwt_public_key
            if secret is None:
                raise Unauthenticated("HS256 需要配置 jwt_private_key")
            return secret.get_secret_value()
        if security.jwt_public_key is None:
            raise Unauthenticated("RS256 需要配置 jwt_public_key")
        return security.jwt_public_key.get_secret_value()

    def verify(self, token: str) -> Claims:
        try:
            payload = jwt.decode(
                token,
                self._key,
                algorithms=[self.algorithm.value],
                audience=self.audience,
                issuer=self.issuer,
                leeway=self.leeway,
                options={"require": ["exp", "sub"]},
            )
        except jwt.ExpiredSignatureError as exc:
            raise TokenExpired("令牌已过期") from exc
        except jwt.PyJWTError as exc:
            raise Unauthenticated("令牌无效") from exc

        try:
            subject = UUID(str(payload["sub"]))
        except (KeyError, ValueError) as exc:
            raise Unauthenticated("令牌缺少合法 sub") from exc

        roles = payload.get("roles") or []
        raw_tenants = payload.get("tenants") or []
        slugs = {str(item) for item in raw_tenants} if isinstance(raw_tenants, (list, tuple)) else set()
        tenant_slug = payload.get("tid")
        if tenant_slug:
            slugs.add(str(tenant_slug))
        return Claims(
            subject=subject,
            roles=frozenset(str(role) for role in roles),
            tenant_slug=tenant_slug,
            tenant_slugs=frozenset(slugs),
        )


__all__ = ["Claims", "JwtVerifier"]
