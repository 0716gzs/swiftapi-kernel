# 稳定性测试报告（2026-11-30）

| 项 | 内容 |
|---|---|
| 对象 | SwiftAPI 0.1.x（单体后端包） |
| 方法 | 进程内 ASGI 负载（`tests/perf/stability.py`）+ 生命周期循环 + 全量回归 ×3 |
| 环境 | macOS / Python 3.12 / SQLite(WAL) 与 PostgreSQL 16（Docker） |
| 结论 | **无错误、无 FD/任务泄漏**；延迟瓶颈全部来自数据库驱动与连接池，不是框架逻辑 |

## 1. 结果总览

### 1.1 混合负载（1000 请求 / 并发 20 / SQLite）

| 指标 | 值 |
|---|---|
| 状态码 | 200 × 800，404 × 200（用例里 1/5 是"未知路径"） |
| 异常 | **0** |
| p50 / p95 / p99 / max | 17.0 / 447.6 / 1195.7 / 4262.2 ms |
| 吞吐 | 186 rps |
| 内存 | current 3.31 MB / peak 4.72 MB |

> p95 高是因为混合了 SQLite 写（单写者 + WAL）与首次连接预热，见 §2 的分项数据。

### 1.2 纯 HTTP（无数据库）

| 并发 | p50 | p95 |
|---|---|---|
| 20 | **0.18 ms** | 0.35 ms |

框架本身的中间件链 + 路由 + 序列化开销在亚毫秒级。

### 1.3 数据库读（`SELECT count(*)`，并发 20）

| 方言 | p50 | p95 | conc=1 基线 |
|---|---|---|---|
| SQLite | 21.2 ms | 26.4 ms | 1.5 ms |
| PostgreSQL | 6.8–7.3 ms | 12.8–19.8 ms | 1.29 ms |

### 1.4 数据库写（`INSERT` + commit，并发 20）

| 方言 | p50 | p95 | max |
|---|---|---|---|
| SQLite | 5.1 ms | 115.1 ms | 760.4 ms |
| PostgreSQL | 8.0 ms | 20.8 ms | 609.5 ms |

### 1.5 生命周期（连续建/拆 10 次）

```
fd    : 7 -> 7        # 无泄漏
tasks : 1 -> 1        # 无悬挂协程
```

### 1.6 回归稳定性

全量测试连续跑 **3 次**：`328 passed, 6 skipped` ×3，无 flaky。

## 2. 发现与处理

### S1（中）只读事务也在提交

读接口走 `async with uow:` 时同样执行 `COMMIT`。PostgreSQL 每次提交是一次 WAL fsync，
远程库上读接口会凭空多 5~10ms。

**处理**：UoW 在退出时判断是否有写入（ORM flush / Core DML / pending 对象）：
- 有写 → `commit()`
- 无写 → `close()`（隐式回滚，不发 COMMIT，且不会让已加载对象过期）

**验证**：`tests/unit/test_uow_semantics.py`
- 只读不调用 `commit`
- 只 `add()` 不 `flush()` 也必须落库（防"漏写"回归）
- 退出代码块后已加载属性仍可读

> 本地 PG 上收益被噪声掩盖（7.3 vs 6.9ms），但语义正确，且在 fsync 昂贵的环境是实打实的。

### S2（低）日志重配依赖 GC 回收文件句柄

反复 `configure_logging` 只 `removeHandler` 不 `close`，句柄要靠 GC 收。

**处理**：显式 `close()`。实测 100 次重配后 FD 稳定在 9（4 个日志文件 + 标准流）。

### S3（信息）`pool_pre_ping` 每请求多一次 roundtrip

默认开启（防失效连接）。实测 PG / 并发 20 / pool 20：

| pre_ping | p50 |
|---|---|
| True | 9.03 ms |
| False | **7.21 ms** |

**处理**：新增 `database.pool_pre_ping`（默认 True，保持安全默认）；
直连数据库或确认网络稳定时可关。

### S4（信息）SQLite 不适合作为生产库

- 读：并发 20 时 p50 21ms（PG 6.8ms），因为 aiosqlite 每连接一线程 + 单文件；
- 写：p95 115ms、max 760ms（单写者锁 + WAL checkpoint）。

**结论**：SQLite 定位为开发/单机低并发；生产用 PG，`pool_size` 建议 20（并发 20 时 p50 从 6.1→约 7ms 内稳定，再大无收益）。

## 2.5 多进程 / 多副本（本轮新增）

用真实 `uvicorn --workers 4` + Redis 共享计数验证（100 个并发请求，`ip_rps=5`）：

| 缓存后端 | 放行数 | 说明 |
|---|---|---|
| `redis` | **5** | 与配置一致，计数跨进程原子（counter 依次 1..5，命中 3 个 worker） |
| `memory`（默认） | **20** | 4 个 worker 各 5/s，实际配额被放大 4 倍 |

**结论**：限流要精确，多进程必须使用共享缓存。
已在 `RateLimitMiddleware` 启动时告警 `rate_limit.per_process_counter`（带 workers 与修法）。

## 2.6 Soak（本轮新增）

`tests/perf/stability.py --duration 90`（并发 8，持续 90 秒）：

| 指标 | 值 |
|---|---|
| 请求数 | 73,995 |
| 吞吐 | 822 rps |
| 错误 | 0 |
| RSS 起/止 | 101.59 → 101.59 MB |
| 增长斜率 | **0.00 MB/min** |

长跑 1 小时用 `--duration 3600`；采样点每 5 秒一个，直接看斜率。

## 2.7 故障注入（本轮新增，`tests/security/test_fault_injection.py`）

| 故障 | 期望 | 实测 |
|---|---|---|
| 数据库连不上 | 503 `DEPENDENCY_UNAVAILABLE`，且不泄漏 SQL/DSN | 通过（此前是 500 + 堆栈） |
| Redis 不可用 | 限流降级为进程内计数，不 500 | 通过（3/3 均 200） |
| 磁盘满（ENOSPC） | 报错且**不留临时文件** | 通过 |
| 归档目录不可写 | 只告警，不删除原日志、不抛异常 | 通过 |

> 修了一处：`ConnectionRefusedError`（asyncpg 连不上时抛的）此前没被映射，
> 直接落到 500；现在与 `DBAPIError` 一起映射为 503，且详情固定文案。

## 3. 复现方式

```bash
# 混合负载 + 生命周期
python tests/perf/stability.py --requests 2000 --concurrency 20 --cycles 20

# 仅机器可读
python tests/perf/stability.py --json

# PG 对比
SWIFTAPI__DATABASE__URL=postgresql+asyncpg://swift:secret@127.0.0.1:5432/swift \
  python tests/perf/stability.py --requests 2000
```

## 4. 未覆盖（如实记录）

| 项 | 原因 |
|---|---|
| 多进程/多副本下的限流与缓存一致性 | 需要 K8s 或 uvicorn workers，进程内测不出 |
| 长时间 soak（>1h）内存曲线 | 单次会话内 tracemalloc 只覆盖本轮；需要独立长跑 |
| 磁盘满 / 网络分区下的上传与迁移 | 需要故障注入（toxiproxy/磁盘配额） |
| Redis/RabbitMQ 断连时的降级 | 已有单元覆盖，未做真实断连压测 |
