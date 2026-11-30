"""稳定性探针：并发正确性 + 生命周期泄漏 + 延迟分位。

    python tests/perf/stability.py --requests 4000 --concurrency 20

不依赖网络：直接打 ASGI app（httpx.ASGITransport），所以测的是框架本身，
而不是 uvicorn/loopback 的噪声。
"""

from __future__ import annotations

import argparse
import asyncio
import gc
import os
import statistics
import time
import tracemalloc
import uuid
from collections import Counter
from pathlib import Path

import httpx
from sqlalchemy.orm import Mapped, mapped_column

from swiftapi.app.factory import build_app
from swiftapi.config.settings import Settings
from swiftapi.db import BaseModel, ShortText, TenantScopedModel, UUIDType

SECRET = "stability-secret-32-bytes-long!!!"


class Probe(TenantScopedModel):
    __tablename__ = "stab_probe"
    __module_schema__ = "stab"
    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(ShortText(64))


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        app={"env": "test"},
        database={"url": f"sqlite+aiosqlite:///{tmp_path}/stab.db"},
        tenant={"enabled": False},
        security={"rate_limit": {"enabled": False}},
        docs={"enabled": False},
        observability={"log_level": "ERROR", "log_format": "json", "log_console": False},
    )


async def _build(tmp_path: Path):
    await asyncio.to_thread(tmp_path.mkdir, parents=True, exist_ok=True)
    app = build_app(_settings(tmp_path), include_builtin_modules=False)
    from swiftapi.core.db.unit_of_work import UnitOfWork

    @app.get("/api/items")
    async def list_items() -> dict[str, int]:
        uow = UnitOfWork(app.state.database.session_factory)
        async with uow:
            from sqlalchemy import func, select

            total = (await uow.session.execute(select(func.count()).select_from(Probe))).scalar() or 0
        return {"total": int(total)}

    @app.post("/api/items")
    async def create_item(payload: dict) -> dict[str, str]:
        uow = UnitOfWork(app.state.database.session_factory)
        async with uow:
            row = Probe(name=str(payload.get("name", "x")))
            uow.session.add(row)
            await uow.session.flush()
        return {"id": str(row.id)}

    @app.get("/api/slow")
    async def slow() -> dict[str, str]:
        await asyncio.sleep(0.001)
        return {"ok": "1"}

    async with app.state.database.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.drop_all)
        await connection.run_sync(BaseModel.metadata.create_all)
    return app


def _fds() -> int:
    for path in ("/dev/fd", "/proc/self/fd"):
        if os.path.isdir(path):
            return len(os.listdir(path))
    return -1


async def _run_load(app, *, total: int, concurrency: int) -> dict[str, object]:
    transport = httpx.ASGITransport(app=app)
    latencies: list[float] = []
    statuses: Counter[int] = Counter()
    errors: Counter[str] = Counter()
    lock = asyncio.Lock()

    async def worker(index: int) -> None:
        async with httpx.AsyncClient(transport=transport, base_url="http://bench") as client:
            while True:
                async with lock:
                    if len(latencies) >= total:
                        return
                    slot = len(latencies)
                    latencies.append(0.0)
                path = ("/api/items", "/api/slow", "/livez", "/openapi.json", "/nope")[slot % 5]
                started = time.perf_counter()
                try:
                    if path == "/api/items" and slot % 2 == 0:
                        response = await client.post(path, json={"name": f"n{slot}"})
                    else:
                        response = await client.get(path)
                    statuses[response.status_code] += 1
                except Exception as exc:
                    errors[type(exc).__name__] += 1
                latencies[slot] = (time.perf_counter() - started) * 1000

    await asyncio.gather(*[worker(i) for i in range(concurrency)])
    ordered = sorted(latencies)

    def pct(p: float) -> float:
        if not ordered:
            return 0.0
        return ordered[min(len(ordered) - 1, int(len(ordered) * p))]

    return {
        "requests": len(ordered),
        "statuses": dict(statuses),
        "errors": dict(errors),
        "p50_ms": round(statistics.median(ordered), 3) if ordered else 0.0,
        "p95_ms": round(pct(0.95), 3),
        "p99_ms": round(pct(0.99), 3),
        "max_ms": round(ordered[-1], 3) if ordered else 0.0,
    }


def _rss_mb() -> float:
    """当前进程 RSS（MB）。macOS 的 ru_maxrss 是字节，Linux 是 KB。"""
    import resource
    import sys

    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return value / (1024 * 1024) if sys.platform == "darwin" else value / 1024


async def _soak(app, *, seconds: int, concurrency: int, interval: float = 5.0) -> dict[str, object]:
    """固定并发跑 N 秒，每 interval 秒采一次 RSS，给出增长斜率。"""
    import gc

    transport = httpx.ASGITransport(app=app)
    stop_at = time.perf_counter() + seconds
    latencies: list[float] = []
    errors: Counter[str] = Counter()
    samples: list[tuple[float, float]] = []
    lock = asyncio.Lock()

    async def worker() -> None:
        async with httpx.AsyncClient(transport=transport, base_url="http://soak") as client:
            while time.perf_counter() < stop_at:
                started = time.perf_counter()
                try:
                    response = await client.get("/api/items")
                    if response.status_code >= 500:
                        errors[str(response.status_code)] += 1
                except Exception as exc:
                    errors[type(exc).__name__] += 1
                async with lock:
                    latencies.append((time.perf_counter() - started) * 1000)

    async def sampler() -> None:
        while time.perf_counter() < stop_at:
            gc.collect()
            samples.append((time.perf_counter(), _rss_mb()))
            await asyncio.sleep(interval)

    gc.collect()
    started_rss = _rss_mb()
    await asyncio.gather(worker_loop := asyncio.create_task(_workers(worker, concurrency)), sampler())
    del worker_loop
    first = samples[0][1] if samples else started_rss
    last = samples[-1][1] if samples else started_rss
    growth = last - first
    slope = growth / max(seconds / 60, 1e-9)
    return {
        "seconds": seconds,
        "requests": len(latencies),
        "rps": round(len(latencies) / seconds, 1),
        "errors": dict(errors),
        "rss_start_mb": round(started_rss, 2),
        "rss_end_mb": round(last, 2),
        "rss_growth_mb": round(growth, 2),
        "rss_slope_mb_per_min": round(slope, 3),
        "samples": [(round(t - samples[0][0], 1), round(v, 1)) for t, v in samples] if samples else [],
    }


async def _workers(worker, concurrency: int) -> None:
    await asyncio.gather(*[worker() for _ in range(concurrency)])


async def _lifecycle_cycles(tmp_path: Path, cycles: int) -> dict[str, int]:
    gc.collect()
    fd_before = _fds()
    tasks_before = len(asyncio.all_tasks())
    for _ in range(cycles):
        app = await _build(tmp_path)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
            await client.get("/livez")
        await app.state.database.aclose()
        if getattr(app.state, "outbound", None) is not None:
            await app.state.outbound.aclose()
    gc.collect()
    return {
        "fd_before": fd_before,
        "fd_after": _fds(),
        "tasks_before": tasks_before,
        "tasks_after": len(asyncio.all_tasks()),
    }


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--requests", type=int, default=2000)
    parser.add_argument("--concurrency", type=int, default=20)
    parser.add_argument("--cycles", type=int, default=20)
    parser.add_argument("--duration", type=int, default=0, help="soak 秒数（0=不跑）")
    parser.add_argument("--tmp", type=Path, default=Path("/tmp/swiftapi-stability"))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    args.tmp.mkdir(parents=True, exist_ok=True)
    tracemalloc.start()
    app = await _build(args.tmp / "load")

    started = time.perf_counter()
    result = await _run_load(app, total=args.requests, concurrency=args.concurrency)
    elapsed = time.perf_counter() - started
    current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    await app.state.database.aclose()
    await app.state.outbound.aclose()

    soak: dict[str, object] | None = None
    if args.duration > 0:
        soak_app = await _build(args.tmp / "soak")
        soak = await _soak(soak_app, seconds=args.duration, concurrency=max(4, args.concurrency // 4))
        await soak_app.state.database.aclose()
        await soak_app.state.outbound.aclose()

    lifecycle = await _lifecycle_cycles(args.tmp / "cycle", args.cycles)

    report = {
        "load": result,
        "throughput_rps": round(result["requests"] / elapsed, 1),
        "memory_current_mb": round(current / 1024 / 1024, 2),
        "memory_peak_mb": round(peak / 1024 / 1024, 2),
        "lifecycle": lifecycle,
        "soak": soak,
    }
    if args.json:
        import json

        print(json.dumps(report, indent=2, ensure_ascii=False))
        return

    print("== 并发负载 ==")
    for key in ("requests", "statuses", "errors", "p50_ms", "p95_ms", "p99_ms", "max_ms"):
        print(f"  {key:10}: {result[key]}")
    print(f"  throughput: {report['throughput_rps']} rps")
    print(f"  memory    : current {report['memory_current_mb']} MB / peak {report['memory_peak_mb']} MB")
    if soak:
        print("== Soak ==")
        for key in ("seconds", "requests", "rps", "rss_start_mb", "rss_end_mb", "rss_growth_mb", "rss_slope_mb_per_min"):
            print(f"  {key:20}: {soak[key]}")
        print(f"  errors              : {soak['errors']}")
    print("== 生命周期 ==")
    print(f"  fd        : {lifecycle['fd_before']} -> {lifecycle['fd_after']}")
    print(f"  tasks     : {lifecycle['tasks_before']} -> {lifecycle['tasks_after']}")


if __name__ == "__main__":
    asyncio.run(main())
