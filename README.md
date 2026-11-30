# SwiftAPI

**异步微服务工程内核** —— **不依赖任何 Web 框架**（无 FastAPI / Starlette / Django / Flask），自研 ASGI 微框架 + Pydantic 契约，补齐"从 hello world 到能上生产"之间那段没人愿意写、但每个团队都要重写一遍的代码。

不是又一个 Web 框架，而是**内核 + 强约定 + 生成器**：显式依赖注入、用例层事务边界、RFC 9457 错误契约、可插拔后端、多方言数据层、双基类模型层、SaaS 多租户。

> 完整设计见 [架构设计文档](docs/后端架构设计/架构设计文档.md)（33 章）。

---

## 当前进度

| 阶段 | 内容 | 状态 |
|---|---|---|
| **P1 内核骨架** | 统一 Settings（含用户模块）、DI 容器、错误契约、可观测性、中间件、双基类模型、探针、CLI | ✅ 已完成（含架构评审修复） |
| **P2 数据层** | 引擎/UoW/CRUD ✅；方言适配器 ✅；迁移引擎 ✅；多租户 resolver ⬜ | 🚧 进行中 |
| **P3 契约层** | StrictModel ✅ / 分页 ✅ / users 五层 ✅ / OpenAPI 定制 ⬜ | 🚧 进行中 |
| **P4 韧性** | 出站客户端 ✅；缓存 ✅；Outbox+中继+幂等 ✅；JWT ✅；限流 ✅；Redis Streams ✅（真实验证）；RabbitMQ 生产端 ✅ | 🚧 进行中 |
| **P5 运维面** | 文档页 ✅；管理后台 ✅（列表/编辑/批量/CSV/局部刷新/审计）；TS 类型生成 ✅ | ✅ 主要能力完成 |

**目前可运行的是内核**：能起服务、能校验配置、能返回标准错误、能出指标和探针、能定义模型。业务模块与数据库连接尚未接入（P2）。

---

## 快速开始

```bash
# 1) 环境：Python 3.12+、uv
uv venv --python 3.12 .venv
source .venv/bin/activate          # 之后 swiftapi / uvicorn 才在 PATH 里
uv pip install -e ".[dev]"

# 2) 启动（开发模式，自动重载）
make dev

# 3) 验证
curl -s localhost:8000/livez      # {"status":"ok"}
curl -s localhost:8000/readyz     # 依赖检查
curl -s localhost:8000/version    # 版本与环境
curl -s localhost:8000/metrics    # Prometheus 指标
curl -s localhost:8000/openapi.json | head -c 200
```

启动后会打印一条 `app.started` 结构化日志，其中 `config` 字段是**脱敏后的生效配置摘要**（含数据库方言、池大小、缓存后端、租户策略、JWT 指纹），排障时第一眼就看它。

### CLI

```bash
swiftapi version          # 版本
swiftapi config show      # 生效配置（密钥只显示指纹）
swiftapi check            # 启动自检：配置 + 依赖图（不连接任何外部服务）
swiftapi run --reload     # 本地启动
```

### 质量门禁

```bash
make check    # = ruff + mypy --strict + import-linter + pytest
make cov      # 覆盖率（当前 87.9%）
```

---

## 已实现的能力

### 1. 统一配置（`config/settings.py`）

**全项目只有一个 `Settings`**：任何模块不得读 `os.environ`，不得自建 `BaseSettings`。

支持 **Django 风格的用户 settings 模块**（配置不写死在代码里）：

```python
# myproject/settings.py
settings = {
    "app": {"name": "orders", "env": "prod"},
    "database": {"url": "postgresql+asyncpg://user:pass@db:5432/orders"},
    "cache": {"enabled": True, "backend": "redis", "url": "redis://cache:6379/0"},
}
```

```bash
export SWIFTAPI_SETTINGS_MODULE=myproject.settings
swiftapi check --settings myproject.settings
```

优先级：`显式传参 > SWIFTAPI__* 环境变量 > .env > 用户模块 > 内核默认值`。

- 嵌套环境变量：`SWIFTAPI__DATABASE__URL`、`SWIFTAPI__CACHE__BACKEND`
- 启动即校验，且**组合非法直接拒绝启动**：

```bash
$ SWIFTAPI__SERVER__WORKERS=4 swiftapi config show
配置校验失败：
  - __root__: 配置组合非法：
  - SQLite 为单写者，SWIFTAPI__SERVER__WORKERS 必须为 1（架构文档 §16.7）
```

已覆盖的规则：SQLite 单写者 / 连接数预算 / 超时预算递减 / redis 无 url / 生产禁用内存缓存 / 生产禁用进程内总线 / 生产 CORS 不得 `*` / 生产开启文档页必须鉴权 / 生产管理后台必须 IP 白名单 / 租户池总量不超库上限。

- `frozen=True`，运行期不可改；密钥一律 `SecretStr`，摘要里只输出指纹。

### 2. 显式 DI 容器（`core/container.py`）

三作用域（`singleton` / `request` / `transient`），**启动期校验依赖图**：

```
依赖图不完整：
  ✗ 缺失 provider: "cache"（被 "service" 依赖）

检测到循环依赖：
  a → b → a

作用域校验失败：
  ✗ 作用域倒挂: singleton 级 "cache" 依赖了 request 级 "session"（路径: cache → session）
```

校验通过后 `seal()` 冻结，运行期注册直接报错。

### 3. 错误契约（`core/errors`）

所有错误统一 `application/problem+json`（RFC 9457），`code` 来自 `ErrorCode` 枚举：

```json
{
  "type": "https://errors.swiftapi.dev/validation",
  "title": "Request validation failed",
  "status": 422,
  "code": "VALIDATION_ERROR",
  "detail": "2 field(s) failed validation",
  "instance": "/users",
  "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736",
  "errors": [{"loc": ["body", "email"], "msg": "String should match pattern ...", "type": "string_pattern_mismatch"}]
}
```

- 32 个错误码已注册（平台 / 多租户 / 用户域），启动时 `assert` 每个码都有 spec；
- 422 **不回显原始输入值**（防止密码进日志/响应）；
- 500 只回固定文案，堆栈只进日志。

### 4. 可观测性（`core/observability`）

- `request_id` / `trace_id` 贯穿：接受 W3C `traceparent`，无则生成，响应头回写；
- 结构化 JSON 日志，字段固定（`method/path/route/status/duration_ms/trace_id/request_id`）；
- Prometheus RED 指标，`route` 标签用**路由模板**（避免用户 ID 打爆基数）；
- `/livez` 不查依赖、`/readyz` 查依赖（1s 超时 + 5s 缓存）、`/metrics`。

### 5. 纯 ASGI 中间件（`core/http/middleware`）

顺序固定：`request_id → security_headers → body_limit → timing → access_log`。

- 全部纯 ASGI（不用 `BaseHTTPMiddleware`，避免额外 task 与缓冲）；
- 请求体超限返回 **problem+json 的 413**（框架自带的返回 text/plain，破坏契约，故自研）；
- 安全头含 CSP / HSTS（生产自动开启）/ XCTO / Referrer-Policy。

### 6. 自研 ASGI 微框架（`core/http`）

零框架依赖，只实现服务端真正需要的六件事：

| 模块 | 职责 |
|---|---|
| `app.py` | `App`：装配、中间件链（后加者在外层）、异常分发、lifespan、OpenAPI 端点 |
| `routing.py` | `Route` / `Router`：`{param}` 路径模板、方法分发、404/405（405 带 `Allow`） |
| `params.py` | 参数绑定：`Path` / `Query` / `Header` / `Body` / `Depends`，Pydantic 校验，失败 → 422 |
| `request.py` | `Request`：headers / query / path_params / body / json / client |
| `responses.py` | `Response` / `JSONResponse`（orjson）/ `PlainText` / `HTML` / `NoContent` |
| `openapi.py` | OpenAPI 3.1 生成：路由 + Pydantic schema + problem+json 响应 |

```python
from swiftapi.core.http import App, Request, Path, Query, Body

app = App(title="demo", version="1.0")

@app.get("/users/{user_id}")
async def get_user(user_id: UUID = Path(), verbose: bool = Query(False)) -> dict:
    return {"id": str(user_id), "verbose": verbose}
```

**为什么自研**（详见 ADR-001）：错误契约必须一个出口（框架自带异常处理会绕过 problem+json）；框架的 deprecated 演进会穿透到业务；OpenAPI 要由我们决定多租户头与错误码；依赖面收敛到 Pydantic + SQLAlchemy。代价是自行维护路由/绑定/OpenAPI 约 1.5k 行。

### 7. 数据层：UoW + CRUD（`swiftapi.db`）

```python
from swiftapi.db import BaseModel, TenantScopedModel, CRUDBase, UnitOfWork

class UserCRUD(CRUDBase[User]):
    pass

async def rename(uow: UnitOfWork, user_id: UUID, name: str) -> None:
    async with uow:                       # 事务边界在用例层
        user = await UserCRUD(User).get_or_raise(uow.session, user_id, tenant_id=tid)
        await UserCRUD(User).update(uow.session, user, {"display_name": name})
```

- **一次用例一个事务**：异常必回滚（集成测试用真实 SQLite 验证）；
- **租户 fail-closed**：租户表查询不给 `tenant_id` 直接抛 `TenantRequired`，不给"忘了传"留余地；
- **软删自动过滤**：`deleted_at IS NULL`，`include_deleted=True` 才看得到；
- **过滤/排序白名单**：未知字段 `ValueError`，避免任意列扫描。

### 8. 五层模块示例：users

```
modules/users/
├── api/users.py        # 只做 HTTP 适配
├── schema/user.py      # Create / Update / Out
├── model/user.py       # TenantScopedModel
├── crud/user.py        # CRUDUser（无业务规则）
├── service/user.py     # 事务边界 + 权限 + 密码哈希
├── policies.py / errors.py / mappers.py
```

```python
@router.post("", status_code=201, response_model=UserOut)
async def create_user(
    payload: UserCreate,
    uow: Annotated[UnitOfWork, Depends("uow")],
    principal: Annotated[Principal, Depends(require_permission("users:write"))],
) -> UserOut: ...
```

端到端已覆盖：跨租户 404、`member` 角色写操作 403、邮箱重复 409、邮箱规范化（大小写）、删除后 404。

### 9. 韧性与事件（P4）

| 组件 | 行为 |
|---|---|
| `retry_async` | 仅幂等重试；指数退避 + 抖动；`idempotent=False` 直接单次执行 |
| `CircuitBreaker` | 滑动窗口失败率 → 打开；`recovery_time_s` 后半开探测；打开即快速失败 |
| `Bulkhead` | 并发 + 排队双上限，满了 `BulkheadFull`（503），不排队雪崩 |
| `OutboxRelay` | 轮询 pending → 投递 → 标记；失败指数退避；超限转 dead |
| `mark_processed` | `(event_id, consumer)` 唯一，重复投递返回 False |
| `JwtVerifier` + `AuthMiddleware` | RS256/HS256，`tid` claim 直接喂给租户解析 |

### 10. 出站客户端与限流

```python
client = OutboundClient(base_url="https://pay.internal", timeout_s=1.0)
response = await client.request("POST", "/charges", json=payload)  # 非幂等：不重试
```

组合顺序固定：**舱壁 → 熔断 → 重试（内含超时）**。舱壁先挡并发，熔断在重试外层（已熔断不再重试），超时保证单次尝试不超预算。

限流：租户 / 用户 / IP 三级 key，1s 窗口原子计数（缓存不可用回落进程内），超限 `429 + Retry-After`。

压测：`make bench BASE_URL=... RPS=500`（k6 脚本在 `tests/perf/load.js`）。

### 11. 文档页与管理后台（P5）

- `/docs`：服务端渲染 `/openapi.json`，**零 CDN、零构建、无 JS**；
- `/admin`：注册模型即得列表/详情/编辑，写操作落 `platform.admin_audit`（before/after diff），CSRF 无状态 HMAC + IP 白名单 + `admin:view/edit` 权限。

### 12. 迁移引擎（`swiftapi db`）

模型是唯一真相，迁移文件只存**目标结构快照**，执行时按当前库 diff 生成 DDL——同一份迁移可在三种方言上跑。

```bash
swiftapi db revision --models myproject.models -m "create order"
swiftapi db upgrade --dir migrations --dry-run    # 先看 SQL
swiftapi db upgrade --dir migrations
swiftapi db history
```

```sql
[OK] CREATE TABLE "sales__order" (
  "id" CHAR(32),
  "code" VARCHAR(32) NOT NULL,
  PRIMARY KEY ("id")
)
```

- **幂等**：第二次 `upgrade` 输出 0 条语句；
- **防篡改**：已应用迁移文件被改 → checksum 不符，拒绝执行；
- **破坏性拦截**：删列/删表默认拒绝，需 `--allow-destructive`；
- **方言差异**：命名空间映射（PG schema / MySQL、SQLite 前缀）、类型按方言编译。

### 13. 双基类模型层（`swiftapi.db`）

```python
from swiftapi.db import BaseModel, TenantScopedModel

class Country(BaseModel):          # 通用表：直接导入，无租户概念
    __tablename__ = "country"
    code: Mapped[str] = mapped_column(ShortText(2), primary_key=True)

class Invoice(TenantScopedModel):  # 租户表：自动加 tenant_id + 索引 + 过滤
    __tablename__ = "invoice"
    id: Mapped[UUID] = mapped_column(UUIDType, primary_key=True)
```

- 声明式 Mixin：`TimestampMixin` / `SoftDeleteMixin` / `VersionMixin` / `AuditMixin`；
- 结构化守卫：重复声明 `tenant_id`、或普通模型偷偷加 `tenant_id` → **直接 `TypeError`**（`__allow_tenant_column__` 是审计类表的显式逃生口）；
- `__snapshot__()` 产出结构快照，供 P2 迁移引擎做 diff；
- 命名约定统一（`ix_` / `uq_` / `ck_` / `fk_` / `pk_`）。

---

## 目录

```
src/swiftapi/
├── app/            # factory（唯一装配入口）/ lifespan / routers
├── config/         # 统一 Settings + 环境差异 + 常量
├── core/
│   ├── container.py        # DI 容器（三作用域 + 启动校验）
│   ├── http/               # 自研 ASGI 微框架（app/routing/params/request/responses/openapi）
│   ├── errors/             # 错误码 / problem+json / 处理器
│   ├── http/middleware/    # 纯 ASGI 中间件（一个文件一个关注点）
│   ├── db/                 # BaseModel / TenantScopedModel / Mixin / 类型 / 健康检查
│   └── observability/      # context / logging / metrics
├── modules/        # 业务模块（P3 起按 api/schema/model/crud/service 五层生成）
├── db.py           # 公共模型 API（业务只从这里导入基类）
└── cli/            # swiftapi 命令行
tests/
├── unit/           # 不连网、不连库、不读真实时钟
└── integration/    # 应用生命周期等
```

---

## 约定（会被 CI 强制执行）

| 约定 | 手段 |
|---|---|
| 禁止引入任何 Web 框架（fastapi / starlette / flask / django） | ruff `banned-api` + import-linter |
| 业务模型只能用 `swiftapi.db.BaseModel` / `TenantScopedModel` | ruff `banned-api` 拦截 `DeclarativeBase` |
| 校验模型只能用 `StrictModel`（P3 提供） | ruff `banned-api` 拦截 `pydantic.BaseModel` |
| `core/app/config` 不得依赖业务模块 | import-linter |
| `config` 不得依赖 `app/core` | import-linter |
| 公共 API 无 `Any` | mypy `--strict` |
| 覆盖率 ≥ 80% | pytest-cov（当前 87.9%） |

---

## 常见问题

**`address already in use`（端口被占用）**

```bash
lsof -tiTCP:8000 -sTCP:LISTEN | xargs kill   # 看是谁占着
swiftapi run --port 8001                     # 或直接换端口
```

> 注意：uvicorn 会先跑 lifespan 再绑端口，所以日志里会先看到 `app.started` 再报 bind 失败——
> 这不是"启动成功后又崩溃"。`swiftapi run` 已内置端口预检并打印占用者 PID。

## 从模板生成一个项目

```bash
swiftapi new project demo --path ./services
cd services/demo
swiftapi db revision --models demo.models -m init --dir migrations
SWIFTAPI__DATABASE__URL=sqlite+aiosqlite:///./demo.db swiftapi db upgrade --dir migrations
uvicorn --factory demo.app:create_app --port 8000
```

生成的模板来自 `examples/helpdesk`（工单系统）：租户表 + 平台表、五层结构、Outbox 事件、管理后台、文档页、迁移。

## 在项目里加一套 CRUD

```bash
swiftapi new resource order --project demo     # model/schema/service/router/test 六件套
pytest demo/resources/order/test_api.py -q     # 2 passed（CRUD 往返 + 跨租户 404）
```

生成的不是 TODO 骨架：事务、租户隔离、分页、事件、测试都已就位，改字段即可用。

## 在项目里加一个接口

```bash
swiftapi new endpoint assign_ticket --project demo --method POST \
  --route "/tickets/{ticket_id}/assign" --prefix "/tickets"
```

生成自包含文件（schema + router + handler），**不需要改 app.py**；默认返回 501，实现后即生效。
详见 [docs/guide/add-endpoint.md](docs/guide/add-endpoint.md)。

## 用框架写一个真实项目（可行性验证）

`examples/helpdesk`（工单系统，8 文件 / ~420 行）覆盖：租户表 + 平台表、五层结构、Outbox 事件、后台、文档、迁移。

```bash
pytest tests/e2e -q        # 8 步完整旅程
```

验证报告与发现的 6 个真实问题：[docs/ops/feasibility-helpdesk.md](docs/ops/feasibility-helpdesk.md)

## 实测与定容（k6，2026-11-29）

```
1500 RPS → p50 0.50ms · p95 1.18ms · 0 错误
3000 RPS → p50 0.32ms · p95 7.42ms · 0 错误
5000 RPS → p50 0.58ms · p95 52.97ms
```

**保守定容：1000 RPS/实例**（观测安全点 1500 RPS @ p99≈2ms，预留 33% 余量）。
压测期间宿主机 load average 8，高 RPS 段有噪声；4000 RPS 目标需独立压测机复测。

故障演练（toxiproxy）：DB 断连 / Redis 超时 / 下游 100% 失败 **4/4 通过**，见 [演练报告](docs/ops/drill-2026-11-29.md)。

## 下一步

1. `core/db/engine.py` + `session.py`：引擎生命周期、只读副本路由、SQLite WAL；
2. `unit_of_work.py`：用例层事务边界（异常必回滚）；
3. `crud/base.py`：分页/过滤/排序/软删/乐观锁；
4. `dialects/`：PG / MySQL / SQLite 适配器与能力矩阵；
5. `migrate/`：模型内省 → 快照 diff → 确定性 DDL → 执行器（含 SQLite batch 重建）。

---

## License

Apache-2.0
