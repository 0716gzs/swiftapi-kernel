# mall —— 商品与订单服务

用 SwiftAPI 写的一个可运行电商后端：**商品目录 + 订单交易**。不是 CRUD demo，
订单里包含真实业务约束：服务端计价、库存防超卖、状态机、幂等重试、租户隔离、
事务内事件。

```
services/mall/
├── conf/settings.py        # 唯一配置来源（多租户 / JWT / 缓存 / 日志 / 上传）
├── app.py                  # 组合根：注册角色、挂路由、注册后台模型、订阅事件
├── router.py               # 三级路由：/api/v1 → apps/<app> → api/*.py
├── models.py               # 迁移入口（聚合所有 ORM 模型）
├── events.py               # Outbox 事件消费 → 订单事件流水
├── apps/
│   ├── catalog/            # 商品：model / schema / crud / service / api
│   └── sales/              # 订单：model / schema / crud / service / api
├── common/enums.py         # 商品状态、订单状态机（纯领域，不依赖 ORM）
├── migrations/             # 迁移文件（目标结构快照，可跑 PG / MySQL / SQLite）
└── tests/test_api.py       # 12 个业务测试
```

## 快速开始

```bash
cd services/mall

# 1) 建表（幂等；第二次执行 0 条语句）
../../.venv/bin/python -m swiftapi.cli.main db upgrade --dir migrations

# 2) 启动（lifespan 会自己拉起 Outbox 中继）
../../.venv/bin/python start.py --reload

# 3) 后台首个账号（Web 不开放注册）
../../.venv/bin/python -m swiftapi.cli.main admin create-user \
  -u admin -p 'MallAdmin2026!' --role admin

# 4) 验收
curl -s localhost:8001/livez
open http://127.0.0.1:8001/docs
open http://127.0.0.1:8001/admin
```

生成 JWT（开发用 HS256，密钥在 `conf/settings.py`）：

```bash
python - <<'PY'
import jwt, uuid
from datetime import UTC, datetime, timedelta
print(jwt.encode({"sub": str(uuid.uuid4()), "roles": ["admin"], "tid": "acme",
                  "iss": "swiftapi", "aud": "swiftapi",
                  "exp": datetime.now(UTC) + timedelta(hours=1)},
                 "mall-dev-secret-please-rotate-32chars", algorithm="HS256"))
PY
```

## 接口

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| POST | `/api/v1/catalog/products` | `catalog:write` | 建商品；支持 `Idempotency-Key` |
| GET | `/api/v1/catalog/products` | `catalog:read` | 分页 + `q` 搜索 + `status` 过滤 + `sort` 白名单 |
| GET | `/api/v1/catalog/products/stats` | `catalog:read` | 按状态统计 |
| GET | `/api/v1/catalog/products/{id}` | `catalog:read` | 详情（读穿缓存 60s） |
| PATCH | `/api/v1/catalog/products/{id}` | `catalog:write` | 改资料；传 `version` 即乐观锁 |
| DELETE | `/api/v1/catalog/products/{id}` | `catalog:write` | 软删；在售商品拒绝删除 |
| POST | `/api/v1/catalog/products/{id}/adjust-stock` | `catalog:write` | 原子调库存（`delta` 可正可负） |
| POST | `/api/v1/catalog/products/{id}/publish` | `catalog:write` | 上架 |
| POST | `/api/v1/catalog/products/{id}/off-sale` | `catalog:write` | 下架 |
| POST | `/api/v1/sales/orders` | `sales:write` | 下单；支持 `Idempotency-Key` |
| GET | `/api/v1/sales/orders` | `sales:read` | 列表；非运营只看自己的订单 |
| GET | `/api/v1/sales/orders/{id}` | `sales:read` | 详情（含明细） |
| POST | `/api/v1/sales/orders/{id}/pay` | `sales:write` | 支付（重复支付幂等成功） |
| POST | `/api/v1/sales/orders/{id}/cancel` | `sales:write` | 取消（未发货归还库存，重复取消幂等） |
| POST | `/api/v1/sales/orders/{id}/ship` | `sales:manage` | 发货（仅运营/管理员） |
| POST | `/api/v1/sales/orders/{id}/complete` | `sales:manage` | 完成 |
| GET | `/api/v1/sales/reports/daily` | `sales:manage` | 销售日报（`days` 1~90） |

角色 → 权限在 `app.py::_register_roles` 里显式注册：

| 角色 | 权限 |
|---|---|
| `admin` | 全部 + 后台权限 |
| `operator` | 商品/订单读写 + 发货 + 只看后台 |
| `viewer` | 只读 |
| `customer` | 商品只读 + 自己的订单读写 |

## 业务规则（都落在 service，不在路由里）

1. **服务端计价**：请求只收 `product_id + quantity`，单价、名称从库里取快照；
   客户端传价格没有入口，避免"改前端价格"。
2. **库存不超卖**：下单用条件 UPDATE `WHERE stock >= qty`，命中 0 行即 409；
   一个订单多件商品时任一失败整单回滚（`async with uow`）。
   `tests/test_api.py::test_concurrent_orders_cannot_oversell` 用两个并发请求验证。
3. **订单状态机**：`common/enums.py::ORDER_TRANSITIONS` 是唯一真值；
   迁移用 `WHERE status = 当前值` 的条件更新，并发支付/取消只有一个成功。
   已支付可取消，已发货/已完成不可取消；取消未发货订单才归还库存。
4. **HTTP 幂等**：`Idempotency-Key` + 请求指纹，同 key 同体重放首次响应
   （`Idempotent-Replayed: true`），同 key 异体 409；记录与业务写入同事务。
5. **租户隔离**：所有业务表继承 `TenantScopedModel`，CRUD 强制 `tenant_id`，
   查询层再自动注入过滤；跨租户访问自然 404。
6. **订单归属**：非 `sales:manage` 只能读写自己的订单；他人订单返回 404，
   不泄露"存在但不属于你"。
7. **事件不丢**：`emit()` 与业务写入同事务；Outbox 中继由 lifespan 启动，
   消费端用 `mark_processed` 做幂等，重复投递只留一条流水。
8. **乐观锁**：商品 PATCH 可带 `version`，条件更新失败即 409 `VERSION_CONFLICT`。

## 配置要点（`conf/settings.py`）

| 配置 | 值 | 为什么 |
|---|---|---|
| `tenant.enabled` | `true` | 演示行级多租户 |
| `tenant.trust_header` | `true`（仅开发） | 方便 `x-tenant-id` 调试；生产必须关 |
| `security.jwt_algorithm` | `HS256`（仅开发） | 生产换 RS256 + 公钥 |
| `cache.backend` | `memory`（仅开发） | 生产换 redis |
| `messaging.backend` | `inprocess`（仅开发） | 生产换 redis_streams / rabbitmq |
| `messaging.outbox_relay_enabled` | `true` | lifespan 自动投递 Outbox |
| `observability.log_*` | 四路落盘 + SQL 日志 | `logs/{app,access,crud,error,sql}.log` |

生产可用环境变量覆盖任意项，例如：

```bash
SWIFTAPI__SECURITY__JWT_ALGORITHM=RS256 \
SWIFTAPI__SECURITY__JWT_PUBLIC_KEY="$(cat public.pem)" \
SWIFTAPI__TENANT__TRUST_HEADER=false \
SWIFTAPI__CACHE__BACKEND=redis SWIFTAPI__CACHE__URL=redis://cache:6379/0 \
python start.py
```

## 测试

```bash
# 从仓库根目录
.venv/bin/python -m pytest services/mall/tests -q
```

覆盖：全生命周期、库存不足整单回滚、租户隔离、权限边界、状态机 + 归还库存、
幂等重放/异体 409、乐观锁、重复 SKU、库存调整、并发防超卖、Outbox 消费、
OpenAPI/文档/探针。

## 压测基线

```bash
# PostgreSQL（推荐）：1000 RPS 读 + 50 RPS 写，0 错误
MODE=read  READ_RATE=1000 DURATION=20s k6 run tests/perf/load.js
MODE=write WRITE_RATE=50   DURATION=20s k6 run tests/perf/load.js
```

2026-12-01 本地实测：PG 读 p95 **5.35ms**、写 p95 **8.11ms**，错误率 0%；
SQLite 在 1000 RPS 出现拐点（p95 1.53s、4.5% 超时），200 RPS 时 p95 4.93ms。
完整数据与复现步骤：[docs/ops/mall-load-2026-12-01.md](https://github.com/0716gzs/SwiftAPI/blob/main/docs/ops/mall-load-2026-12-01.md)。

## 运维命令

```bash
swiftapi check                 # 配置 + 依赖图自检（不连外部服务）
swiftapi config show           # 生效配置（密钥只显示指纹）
swiftapi db history            # 迁移历史
swiftapi openapi spec --out openapi.json
swiftapi openapi ts --out clients/ts/types.ts
swiftapi audit verify          # 后台操作审计哈希链
swiftapi logs status           # 归档状态
```

## 已知取舍

- 支付是"状态迁移"，没有接真实支付网关；要接时在 `OrderService.pay` 里
  先调 `OutboundClient`（内置 SSRF 防护 + 舱壁/熔断/重试），成功后再迁移状态。
- 库存扣减与订单写入在同一库事务；跨库/跨服务场景需要 Saga 或预占表，
  生成器不负责这类分布式事务。
- 租户目录是静态注册（`DEV_TENANTS`）；接入平台租户表时替换
  `app.state.tenant_catalog` 的实现即可，接口不变。
