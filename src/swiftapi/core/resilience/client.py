"""出站客户端：把超时/舱壁/熔断/重试按正确顺序串起来（架构文档 §10.8）。

组合顺序：`bulkhead → circuit → retry(timeout(request))`
- 舱壁最外层：先限制并发，避免把下游打爆；
- 熔断在重试外层：已熔断就不再重试；
- 超时在最内层：保证每次尝试都在预算内。
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import httpx

from swiftapi.core.resilience.bulkhead import Bulkhead
from swiftapi.core.resilience.circuit_breaker import CircuitBreaker
from swiftapi.core.resilience.retry import RetryPolicy, retry_async

if TYPE_CHECKING:
    from swiftapi.config.settings import Settings

IDEMPOTENT_METHODS = frozenset({"GET", "HEAD", "PUT", "DELETE", "OPTIONS"})


class TransientHttpError(RuntimeError):
    """5xx：可重试的瞬时失败（4xx 不重试，重试也不会变好）。"""

    def __init__(self, status_code: int, url: str) -> None:
        self.status_code = status_code
        super().__init__(f"{status_code} from {url}")


class BlockedDestination(ValueError):
    """出站目标命中了 SSRF 防护（内网/元数据/非 http(s)）。"""


_BLOCKED_HOSTNAMES = frozenset(
    {"localhost", "localhost.localdomain", "metadata", "metadata.google.internal"}
)


def _is_public_ip(raw: str) -> bool:
    address = ipaddress.ip_address(raw)
    return not (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_reserved
        or address.is_multicast
        or address.is_unspecified
    )


class OutboundClient:
    def __init__(
        self,
        *,
        base_url: str = "",
        timeout_s: float = 1.0,
        verify_tls: bool = True,
        transport: httpx.AsyncBaseTransport | None = None,
        retry: RetryPolicy | None = None,
        breaker: CircuitBreaker | None = None,
        bulkhead: Bulkhead | None = None,
        allow_private: bool = False,
        allowed_hosts: tuple[str, ...] | None = None,
        check_dns: bool | None = None,
    ) -> None:
        self.timeout_s = timeout_s
        self.retry = retry or RetryPolicy(
            max_attempts=3,
            base_delay_s=0.05,
            max_delay_s=0.5,
            retry_on=(TimeoutError, ConnectionError, TransientHttpError),
        )
        self.breaker = breaker or CircuitBreaker(name="outbound")
        self.bulkhead = bulkhead or Bulkhead(name="outbound")
        self.allow_private = allow_private
        self.allowed_hosts = allowed_hosts
        # 真实网络默认做 DNS 解析校验；注入 transport（测试）时跳过，避免离线解析失败
        self.check_dns = transport is None if check_dns is None else check_dns
        self._client = httpx.AsyncClient(
            base_url=base_url,
            timeout=httpx.Timeout(timeout_s),
            verify=verify_tls,
            transport=transport,
            headers={"user-agent": "swiftapi-outbound/0.1"},
        )

    @classmethod
    def from_settings(cls, settings: Settings) -> OutboundClient:
        """按项目配置构造（`SWIFTAPI__OUTBOUND__*` 或 settings.py 的 outbound 段）。"""
        cfg = settings.outbound
        return cls(
            timeout_s=cfg.timeout_s,
            allow_private=cfg.allow_private,
            allowed_hosts=tuple(cfg.allowed_hosts) or None,
            check_dns=cfg.check_dns,
        )

    async def _candidate_ips(self, host: str, port: int) -> set[str]:
        try:
            return {str(ipaddress.ip_address(host))}
        except ValueError:
            pass
        if not self.check_dns:
            return set()
        loop = asyncio.get_running_loop()
        try:
            infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise BlockedDestination(f"无法解析主机: {host}") from exc
        return {str(info[4][0]) for info in infos}

    async def _guard(self, url: str) -> None:
        """SSRF 防护：协议白名单 + 主机黑名单 + 私网 IP 校验（可选 DNS 解析）。"""
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"}:
            raise BlockedDestination(f"不支持的协议: {parts.scheme or '(none)'}")
        if parts.username or parts.password:
            raise BlockedDestination("URL 不允许携带凭据")

        host = parts.hostname
        if not host:
            raise BlockedDestination("URL 缺少主机")
        if self.allow_private:
            return

        normalized = host.lower().rstrip(".")
        if normalized in _BLOCKED_HOSTNAMES:
            raise BlockedDestination(f"禁止访问主机: {host}")

        if self.allowed_hosts is not None and not any(
            normalized == item.lower() or normalized.endswith(f".{item.lower()}")
            for item in self.allowed_hosts
        ):
            raise BlockedDestination(f"主机不在白名单: {host}")

        port = parts.port or (443 if parts.scheme == "https" else 80)
        for candidate in await self._candidate_ips(host, port):
            if not _is_public_ip(candidate):
                raise BlockedDestination(f"禁止访问内网地址: {host} -> {candidate}")

    async def request(
        self,
        method: str,
        url: str,
        *,
        idempotent: bool | None = None,
        **kwargs: Any,
    ) -> httpx.Response:
        is_idempotent = (
            idempotent if idempotent is not None else method.upper() in IDEMPOTENT_METHODS
        )

        if not urlsplit(url).scheme and self._client.base_url:
            url = str(self._client.base_url.join(url))
        await self._guard(url)

        async def once() -> httpx.Response:
            response = await self._client.request(method, url, **kwargs)
            if response.status_code >= 500:
                raise TransientHttpError(response.status_code, url)
            return response

        async with self.bulkhead:
            return await self.breaker.call(
                lambda: retry_async(once, policy=self.retry, idempotent=is_idempotent)
            )

    async def aclose(self) -> None:
        await self._client.aclose()


__all__ = ["IDEMPOTENT_METHODS", "BlockedDestination", "OutboundClient", "TransientHttpError"]
