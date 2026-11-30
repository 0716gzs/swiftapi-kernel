# 盲区收口：RabbitMQ / Redis Streams / 多方言 upsert（2026-11-30）

| 项 | 内容 |
|---|---|
| 目标 | 把"默认测试跑不到、线上一定跑得到"的三块接进真实依赖 |
| 环境 | 沙箱：Docker（postgres:16 / mysql:8 / rabbitmq:3.13）+ 本地 redis 7 |
| 结果 | **三块全部跑通，并发现 1 个消息丢失缺陷、修复 2 处实现问题** |

## 1. RabbitMQ 消费链路（真实 broker）

新增 `tests/integration/test_rabbitmq.py`（3 例）：

| 用例 | 断言 |
|---|---|
| publish → consume → ack | 收到消息，且第二次 `run_once` 返回 0（已 ACK，无残留） |
| handler 抛错 | `nack(requeue=False)` → **DLX 死信队列计数 ≥ 1** |
| 连发 3 条 | 同一消费者按发布顺序收到 `0,1,2` |

### 发现的缺陷：先发布的消息被静默丢弃

**现象**：首次运行全部失败，消费者一条都收不到。

**根因**：原实现按 `group` 命名队列（`swiftapi.events.{group}`），队列只在 `run_once()` 时才声明。
而 topic exchange 在**没有绑定队列时直接丢弃消息**——于是"relay 先投递、consumer 后启动"的常见顺序会丢事件。

**修复**：改为**单一持久队列**（`swiftapi.events`）绑定 `#`，在 `_ensure()` 时就声明；
`group` 仅作为消费者标签，不再参与队列命名。这样发布与消费的先后顺序无关。

**影响**：不修的话，生产上 relay 与 consumer 的启动顺序一旦反了，事件就永久丢失——而且没有任何报错。

### 另一处修正

`aio-pika` 在队列为空时抛 `QueueEmpty`（不是返回 `None`），原 `run_once` 没接住。

## 2. Redis Streams（真实 Redis）

`SWIFTAPI_TEST_REDIS_URL=redis://127.0.0.1:6399/0 pytest tests/integration/test_streams.py` → **3 passed**：

- 发布 → 消费组读取 → ACK 后 pending=0
- handler 失败 → 不 ACK，pending=1（留给重投）
- `claim_stale` 重投后处理成功、pending 归零

## 3. PG / MySQL 的真实 upsert

消费幂等 `mark_processed()` 三个分支现在都在**真库**上跑过：

| 方言 | SQL | 结果 |
|---|---|---|
| SQLite | `INSERT ... ON CONFLICT DO NOTHING` | 集成套件通过 |
| PostgreSQL | `ON CONFLICT DO NOTHING` + `rowcount` | 集成套件通过 |
| MySQL | `INSERT IGNORE` + `rowcount` | 集成套件通过 |

全量集成在两个方言上各跑一遍：

```
PostgreSQL + Redis + RabbitMQ：74 passed
MySQL      + Redis + RabbitMQ：74 passed
```

## 4. 接进 CI

新增 `.github/workflows/ci.yml`：

- `quality`：ruff / mypy / import-linter / 单测 + 覆盖率门禁 85%
- `integration`：起 postgres / mysql / redis / rabbitmq 四个 service，
  依次跑 **sqlite → postgres → mysql** 三轮集成 + e2e/生成器元测试

本地等价命令：

```bash
make test-services        # 需要本地起 redis + rabbitmq
make test-matrix PG_URL=... MY_URL=...
```

## 5. 仍然没有覆盖的（如实记录）

| 项 | 原因 |
|---|---|
| RabbitMQ 的 `start()` 长驻消费循环 | 需要进程级跑批；`run_once` 已覆盖核心语义 |
| Streams 的 `XADD maxlen` 裁剪行为 | 需要灌满 10 万条，CI 成本高 |
| 多副本下的限流一致性 | 需要 K8s/多进程环境 |
