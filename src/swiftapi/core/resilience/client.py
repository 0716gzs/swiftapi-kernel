"""出站客户端：把超时/舱壁/熔断/重试按正确顺序串起来（架构文档 §10.8）。

组合顺序：`bulkhead → circuit → retry(timeout(request))`
- 舱壁最外层：先限制并发，避免把下游打爆；
- 熔断在重试外层：已熔断就不再重试；
- 超时在最内层：保证每次尝试都在预算内。
"""

from __future__ import annotations

from typing import Any

import httpx

from swiftapi.core.resilience.bulkhead import Bulkhead
from swiftapi.core.resilience.circuit_breaker import CircuitBreaker
from swiftapi.core.resilience.retry import RetryPolicy, retry_async

IDEMPOTENT_METHODS = frozenset({"GET", "HEAD", "PUT", "DELETE", "OPTIONS"})


class TransientHttpError(RuntimeError):
    """5xx：可重试的瞬时失败（4xx 不重试，重试也不会变好）。"""

    def __init__(self, status_code: int, url: str) -> None:
        self.status_code = status_code
        super().__init__(f"{status_code} from {url}")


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
        self._client = httpx.AsyncClient(
            base_url=base_url,
            timeout=httpx.Timeout(timeout_s),
            verify=verify_tls,
            transport=transport,
            headers={"user-agent": "swiftapi-outbound/0.1"},
        )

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


__all__ = ["IDEMPOTENT_METHODS", "OutboundClient", "TransientHttpError"]
