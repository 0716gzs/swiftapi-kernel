"""轻量压测：asyncio + httpx，用于本机基线与回归（k6 未安装时的替代）。

    python tests/perf/load.py --url http://127.0.0.1:8015/livez --total 5000 --concurrency 50

输出 JSON：RPS / p50 / p95 / p99 / 错误数。不是 k6 的替代品，但能给出可回归的数字。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time

import httpx


async def _worker(
    client: httpx.AsyncClient,
    url: str,
    count: int,
    latencies: list[float],
    errors: list[str],
) -> None:
    for _ in range(count):
        started = time.perf_counter()
        try:
            response = await client.get(url)
        except Exception as exc:
            errors.append(type(exc).__name__)
            continue
        latencies.append((time.perf_counter() - started) * 1000)
        if response.status_code != 200:
            errors.append(str(response.status_code))


async def run(url: str, total: int, concurrency: int) -> dict[str, float | int]:
    latencies: list[float] = []
    errors: list[str] = []
    per_worker = max(1, total // concurrency)

    limits = httpx.Limits(max_connections=concurrency, max_keepalive_connections=concurrency)
    async with httpx.AsyncClient(limits=limits, timeout=5.0) as client:
        await client.get(url)  # 预热
        started = time.perf_counter()
        await asyncio.gather(
            *(_worker(client, url, per_worker, latencies, errors) for _ in range(concurrency))
        )
        elapsed = time.perf_counter() - started

    latencies.sort()
    count = len(latencies) or 1

    def pct(p: float) -> float:
        return round(latencies[min(count - 1, int(count * p))], 2)

    return {
        "url": url,  # type: ignore[dict-item]
        "requests": len(latencies),
        "errors": len(errors),
        "duration_s": round(elapsed, 3),
        "rps": round(len(latencies) / elapsed, 1),
        "p50_ms": pct(0.50),
        "p95_ms": pct(0.95),
        "p99_ms": pct(0.99),
        "max_ms": round(latencies[-1], 2) if latencies else 0.0,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000/livez")
    parser.add_argument("--total", type=int, default=3000)
    parser.add_argument("--concurrency", type=int, default=50)
    args = parser.parse_args()
    print(json.dumps(asyncio.run(run(args.url, args.total, args.concurrency)), ensure_ascii=False))


if __name__ == "__main__":
    main()
