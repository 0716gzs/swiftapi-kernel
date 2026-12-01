# 能力矩阵（Capability Matrix）

这份表是**产品边界**，不是路线图愿望清单。表里写 `❌` 的能力，代码会在启动期拒绝配置，
而不是"配了但行为未定义"。

## 多租户隔离

| 隔离级别 | 状态 | 适用场景 | 说明 |
|---|---|---|---|
| **行级（row）** | ✅ 可用 | 绝大多数 SaaS：租户量中等、共享 schema | 所有租户表带 `tenant_id`，ORM 查询自动注入过滤 + CRUD fail-closed |
| **schema 级** | ✅ 可用（PostgreSQL） | 租户需要独立表/索引/迁移窗口 | 每租户一个 schema，连接 `search_path` 指向它；`swiftapi db upgrade --tenant-schema tenant_acme` 初始化 |
| **database 级** | ✅ 可用（PG/MySQL/SQLite 文件） | 强合规、单租户独立库/备份 | 每租户一个库；`tenant.database_url_template` + `swiftapi db upgrade --database-url ...` 初始化 |
| hybrid | ❌ 未实现 | 大客户独立库 + 小客户共享 | 启动期拒绝 |

### 行级隔离的保证

1. `TenantScopedModel` 的表**必须**带 `tenant_id`；
2. `CRUDBase` 的读写都要求显式 `tenant_id`，拿不到直接 `TenantRequired`（fail closed）；
3. 查询层再注入一次 `tenant_id` 过滤（纵深防御，防手写 SQL 漏条件）；
4. JWT `tid` claim 与请求租户不一致 → `TENANT_MISMATCH`；未知租户 → `TENANT_REQUIRED`；
5. 跨租户按主键访问返回 **404**，不泄露"存在但不属于你"。

### schema / database 隔离的保证

1. 业务请求的 `uow` 由 `TenantDatabaseRouter` 按当前 `TenantContext` 选库/schema，
   不是只在 SQL 里加条件；
2. schema 级把连接 `search_path` 设到租户 schema，DDL/查询都不落 public；
3. database 级用独立连接串，租户之间不共享连接池；
4. 迁移命令支持按租户库/schema 初始化：`--database-url` / `--tenant-schema`；
5. 物理隔离下 `tenant_id` 仍保留（纵深防御 + 行级审计），但不再是唯一隔离手段。

### schema / database 的运维边界

- **platform 表（outbox / admin / idempotency）也建在租户库/schema 内**：
  后台与中继需要按租户运行，或把事件投递切到 MQ；共享一个全局中继只处理主库；
- 连接数 = 租户数 × 池大小，必须用 `tenant.max_pools` / `pool_size_per_tenant` 控制；
- schema 级仅 PostgreSQL；MySQL 的 schema 等价 database，请用 `database` 策略；
- 租户创建/删除/备份是运维动作，框架只提供迁移入口，不做自动建租户。

### 行级隔离**不**保证

- 不同租户的物理隔离：同一个库、同一张表，DBA/备份文件能看到所有租户；
- 单租户独立备份/恢复/迁移窗口；
- 租户级索引、租户级加密密钥、租户级资源配额（noisy neighbor）；
- 手写原生 SQL 的自动隔离：`text()` / `exec_driver_sql()` 必须自己带 `tenant_id`。

> 需要上述任一能力时，正确做法是**一个租户一个部署/一个库**，而不是在本框架里打开一个
> 未实现的 `strategy`。这也是 `schema`/`database` 被启动期拒绝的原因。

## 其它能力边界

| 能力 | 状态 | 说明 |
|---|---|---|
| 迁移：建表/加列/改类型 | ✅ | 三方言（SQLite/PG/MySQL） |
| 迁移：SQLite 删列/改约束 | ❌ | 需要 batch 重建，当前报错并提示手写迁移 |
| 分页：offset | ✅ | 适合前 10 万行 |
| 分页：游标 | ❌ | 深翻页请用业务键（如 `created_at,id`）自行实现 |
| Outbox 投递 | ✅ | 至少一次；租约 + PG/MySQL `SKIP LOCKED` |
| 分布式事务 / Saga | ❌ | 只保证本地事务 + 事件最终一致 |
| Redis Streams / RabbitMQ | ✅ | 需要真实依赖，CI 有集成测试 |
| MongoDB 缓存/文档 | ❌ | 配置入口存在，实现会抛 `NotImplementedError` |
| OTel 导出 | ❌ | `observability.otel_enabled` 启动即拒绝；当前只提供 trace_id 贯穿与日志 |
| 管理后台 | ✅ | 服务端渲染，账号/CSRF/审计/IP 白名单 |
| TS 类型生成 | ✅ | 不含客户端 SDK |
| Python 版本 | 3.12 / 3.13 | CI 矩阵验证 |
| 生产使用 SQLite | ❌ 默认拒绝 | 单写者 + 1000 RPS 实测超时；`database.allow_sqlite_in_prod=true` 可显式豁免 |

## 发布渠道

- 源码/Issue：<https://github.com/0716gzs/SwiftAPI>
- 包名：`swiftapi`（PyPI）
- 安全报告：见 [SECURITY.md](../../SECURITY.md)
