# SwiftAPI

[![PyPI](https://img.shields.io/pypi/v/swiftapi-kernel?color=blue)](https://pypi.org/project/swiftapi-kernel/)
[![Python](https://img.shields.io/pypi/pyversions/swiftapi-kernel)](https://pypi.org/project/swiftapi-kernel/)
[![CI](https://github.com/0716gzs/swiftapi-kernel/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/0716gzs/swiftapi-kernel/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](https://github.com/0716gzs/swiftapi-kernel/blob/main/LICENSE)
[![Typed](https://img.shields.io/badge/typing-py.typed-blue)](https://github.com/0716gzs/swiftapi-kernel/blob/main/src/swiftapi/py.typed)

**异步微服务工程内核** —— **不依赖任何 Web 框架**（无 FastAPI / Starlette / Django / Flask），自研 ASGI 微框架 + Pydantic 契约，补齐"从 hello world 到能上生产"之间那段没人愿意写、但每个团队都要重写一遍的代码。

不是又一个 Web 框架，而是**内核 + 强约定 + 生成器**：显式依赖注入、用例层事务边界、RFC 9457 错误契约、可插拔后端、多方言数据层、双基类模型层、SaaS 多租户。

> 完整设计见《架构设计文档》（33 章，随源码在本地 `docs/` 维护，不随公开仓库分发）。

---

## 当前进度

| 阶段 | 内容 | 状态 |
|---|---|---|
| **P1 内核骨架** | 统一 Settings（含用户模块）、DI 容器、错误契约、可观测性、中间件、双基类模型、探针、CLI | ✅ 已完成（含架构评审修复） |
| **P2 数据层** | 引擎/UoW/CRUD；方言适配器；迁移引擎；多租户 resolver（row / schema / database） | ✅ 主要能力完成 |
| **P3 契约层** | StrictModel / 分页 / users 五层 / OpenAPI 3.1 生成 | ✅ 主要能力完成 |
| **P4 韧性** | 出站客户端；缓存；Outbox + 中继 + 幂等；JWT；限流；Redis Streams；RabbitMQ 生产端 | ✅ 主要能力完成 |
| **P5 运维面** | 文档页；管理后台（列表/编辑/批量/CSV/审计）；TS 类型生成 | ✅ 主要能力完成 |

**能直接跑的不只是内核**：`services/mall` 是一个完整业务服务（商品 + 订单：服务端计价、
库存防超卖、状态机、HTTP 幂等、Outbox 自动中继、后台、迁移、12 个测试），
`examples/helpdesk` 是最小五层示例。

---

## 从 0 到 1：初次上手规范

> 本节是**唯一权威上手路径**：安装 → 命令创建项目 → 建库 → 自检 → 启动 → 加第一个业务接口。
> 下面每条命令都在 macOS / Python 3.12 上实测过，输出即真实输出（版本号会随发布变化）。
> 环境要求：**Python ≥ 3.12**（3.13 已验证）。

### 第 0 步：检查环境

```bash
python -V      # 必须 3.12 或更高
pip -V         # 或使用 uv
```

### 第 1 步：安装内核

```bash
pip install swiftapi-kernel          # 或：uv pip install swiftapi-kernel
swiftapi version              # → swiftapi 0.1.0
```

默认依赖已包含 **SQLite 驱动 + uvicorn + httpx**，装完即可跑通全流程。按需加后端（不改代码，只改配置）：

```bash
pip install "swiftapi-kernel[postgres]"   # asyncpg
pip install "swiftapi-kernel[mysql]"      # asyncmy
pip install "swiftapi-kernel[cache]"      # redis
pip install "swiftapi-kernel[rabbitmq]"   # aio-pika
```

### 第 2 步：用命令创建项目

```bash
mkdir myservice && cd myservice
swiftapi new project myservice --path .
```

真实输出：

```
已生成 myservice（10 个 Python 文件）
下一步：cd myservice && swiftapi db revision --models myservice.models -m init --dir migrations && swiftapi db upgrade --dir migrations
启动：cd myservice && swiftapi run --port 8000
```

生成的结构（`myservice/myservice/` 就是你自己的项目包）：

| 文件 | 作用 | 你要不要动 |
|---|---|---|
| `settings.py` | **唯一需要改的配置** | ✅ 必改 |
| `app.py` | 装配入口 `create_app()`：注册模型 / 路由 / 消费者 / 角色 | 加模块时动 |
| `models.py` | ORM 模型（`BaseModel` / `TenantScopedModel` 双基类） | 写业务时动 |
| `schemas.py` | 请求/响应契约（`StrictModel`） | 写业务时动 |
| `service.py` | 用例层，**事务边界在这里** | 写业务时动 |
| `api.py` | 路由（把 service 暴露成 HTTP） | 写业务时动 |
| `endpoints/` | 自包含端点包，放进来自动装配 | 小功能用 |
| `events.py` | 事件消费者（Outbox / MQ） | 需要时动 |
| `resources/` | 资源五件套，由生成器填充 | 用生成器 |
| `README.md` | 本项目说明 | 可改 |

### 第 3 步：改配置（`myservice/settings.py`）

```python
settings = {
    "app": {"name": "myservice", "env": "dev"},
    "database": {"url": "sqlite+aiosqlite:///./myservice.db"},   # 换 PG/MySQL 只改这一行
    "tenant": {"enabled": True, "resolver": ["jwt", "header"], "default_slug": "acme"},
    "security": {
        "jwt_algorithm": "HS256",
        "jwt_private_key": "myservice-dev-secret-please-rotate-32",
        "allow_insecure": True,          # 仅开发；prod 强制 RS256
    },
    "admin": {"enabled": True},
    "docs": {"enabled": True, "title": "myservice API"},
    "observability": {"log_level": "INFO", "log_format": "console"},
}
```

| 配置项 | 说明 |
|---|---|
| `app.env` | `dev` / `test` / `prod`；`prod` 会开启严格校验（禁 SQLite、禁 HS256、要求密钥长度） |
| `database.url` | 方言由 URL scheme 决定：`sqlite+aiosqlite:///`、`postgresql+asyncpg://`、`mysql+asyncmy://` |
| `tenant.enabled` | 多租户开关；`resolver` 决定从 JWT 还是 Header 取租户 |
| `docs.enabled` | 是否挂载 `/docs` 文档页与管理后台 |

确认配置到底读到了什么（密钥只显示指纹）：

```bash
swiftapi config show
```

### 第 4 步：生成迁移并建表

```bash
cd myservice
swiftapi db revision --models myservice.models -m init --dir migrations
swiftapi db upgrade --dir migrations
swiftapi db history
```

真实输出（首行为配置来源，排障第一眼就看它）：

```
配置: myservice.settings（自动发现） → sqlite /abs/path/myservice/myservice.db
已生成 migrations/20261201070715_6f3cb3.py（10 张表）
...
[OK] CREATE INDEX "ix_ticket_audit_created_at" ON "ticket_audit" ("created_at")
已执行 32 条语句
```

想先看 SQL 不执行：`swiftapi db upgrade --dir migrations --dry-run`。

### 第 5 步：启动自检（不连任何外部服务）

```bash
swiftapi check
```

```
             启动自检
┏━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ 检查项     ┃ 结果                                ┃
┡━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ 配置加载   │ OK                                  │
│ 依赖图     │ OK（4 个 provider）                 │
│ 数据库方言 │ sqlite                              │
│ 多租户     │ 开启                                │
│ 项目应用   │ OK（myservice.app:create_app，5 个路径）│
└────────────┴─────────────────────────────────────┘
```

这一步会真正 import 你的项目并生成一次 OpenAPI——**路由写错、依赖循环、配置缺项都会在这里先炸**，而不是等启动后 500。

### 第 6 步：启动服务并验证

```bash
swiftapi run --reload --port 8000
```

| 地址 | 期望 |
|---|---|
| `http://127.0.0.1:8000/livez` | `{"status":"ok"}` |
| `http://127.0.0.1:8000/readyz` | 各依赖健康状态 |
| `http://127.0.0.1:8000/version` | 名称 / 版本 / 环境 |
| `http://127.0.0.1:8000/docs` | 文档页（`docs.enabled=true`） |
| `http://127.0.0.1:8000/metrics` | Prometheus 指标 |
| `http://127.0.0.1:8000/openapi.json` | OpenAPI 3.1 契约 |

```bash
curl -s localhost:8000/livez      # {"status":"ok"}
curl -s localhost:8000/readyz     # {"status":"ok","version":"0.1.0","checks":[...]}
curl -s localhost:8000/version    # {"name":"myservice","version":"0.1.0","env":"dev"}
```

启动日志里会有一条 `app.started`，其 `config` 字段是**脱敏后的生效配置摘要**（方言、池大小、缓存后端、租户策略、JWT 指纹）。

### 第 7 步：加第一个业务能力（用生成器，不手写样板）

⚠️ 生成器按 `--project <包名>` 找你当前目录下的项目包，**要在项目的父目录执行**；
而 `check` / `run` / `db` 要在**项目根目录执行**（CLI 以当前工作目录为项目根）。

```bash
cd ..        # 回到 myservice/myservice 的上一层，即 myservice/
swiftapi new resource order --project myservice          # model/schemas/service/router/test 五件套
swiftapi new endpoint assign_ticket --project myservice --method POST
```

```
  - resources/order/model.py
  - resources/order/schemas.py
  - resources/order/service.py
  - resources/order/router.py
  - resources/order/test_api.py
下一步：
  1) 迁移：swiftapi db revision --models myservice.models -m 'add order'
  2) 测试：pytest resources/order/test_api.py -q
已生成 myservice/endpoints/assign_ticket.py
启动后即生效（自动装配）：/assign-ticket/；当前返回 501，请实现 assign_ticket()。
```

生成完补迁移并重启：

```bash
cd myservice
swiftapi db revision --models myservice.models -m "add order" --dir migrations
swiftapi db upgrade --dir migrations
swiftapi check && swiftapi run --reload --port 8000
```

### 第 8 步：上线前清单

| 项 | 做法 |
|---|---|
| 环境 | `app.env = "prod"`（触发严格校验：禁 SQLite、禁 HS256、密钥长度） |
| 数据库 | `database.url` 换成 `postgresql+asyncpg://...` 或 `mysql+asyncmy://...`，并跑 `swiftapi db upgrade` |
| 密钥 | `jwt_algorithm = "RS256"` + 真实私钥；`allow_insecure = false` |
| 启动方式 | 生产别用 `swiftapi run`，用 `uvicorn --factory myservice.app:create_app --host 0.0.0.0 --port 8000 --workers N` |
| 观测 | 保留 `/metrics`、`/readyz`；把 `log_format` 切 `json` 便于采集 |
| 契约 | `swiftapi openapi spec --out openapi.json` 提交，PR 可 diff |

### 常见问题

| 现象 | 原因与解法 |
|---|---|
| `端口 8000 已被占用，占用者：PID xxx` | 换端口 `swiftapi run --port 8001`，或 `lsof -tiTCP:8000 -sTCP:LISTEN \| xargs kill` |
| `找不到配置` / 用了内核默认值 | CLI 以**当前目录**为项目根：先 `cd` 进项目根目录，或显式 `--settings myservice.settings` |
| `找不到项目目录: myservice` | 生成器要在项目包的**父目录**执行，`--project` 写包名 |
| 换了目录后数据"不见了" | SQLite 相对路径相对**当前工作目录**：用绝对路径或固定工作目录 |
| Windows 控制台中文乱码 | `chcp 65001` 或设 `PYTHONUTF8=1` |
| `prod` 启动被拒 | 严格校验：关 SQLite（或显式 `allow_sqlite_in_prod`）、HS256 换 RS256 |

---

## 快速开始

```bash
# 方式 A：从 PyPI 安装（默认依赖已包含 SQLite / uvicorn / httpx）
pip install swiftapi-kernel
swiftapi version
swiftapi new project demo --path .
```

```bash
# 方式 B：从源码开发
# 1) 环境：Python 3.12+、uv
uv venv --python 3.12 .venv
source .venv/bin/activate          # 之后 swiftapi / uvicorn 才在 PATH 里（Windows：.venv\Scripts\activate）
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

> 依赖清单：`requirements.txt` 是运行时固定版本，`requirements-dev.txt` 额外含测试/静态检查工具，
> 两者都由 `make req` 从 `uv.lock` 导出。改完 `pyproject.toml` 的依赖后重跑 `make req` 并提交，
> 保证本地、CI、PyPI 安装三处解析结果一致。

启动后会打印一条 `app.started` 结构化日志，其中 `config` 字段是**脱敏后的生效配置摘要**（含数据库方言、池大小、缓存后端、租户策略、JWT 指纹），排障时第一眼就看它。

### CLI

```bash
swiftapi version          # 版本
swiftapi config show      # 生效配置 + 来源（读了哪个 settings、连的哪个库）
swiftapi check            # 启动自检：配置 + 依赖图（不连接任何外部服务）
swiftapi run --reload     # 本地启动
```

### 质量门禁

```bash
python tests/perf/stability.py --requests 2000   # 稳定性探针（并发/泄漏/分位）
make check         # ruff + mypy --strict + import-linter + pytest（含 services/mall）
make cov           # 覆盖率（当前 87.3%，门槛 85%；模板/CLI 不计入）
make audit         # bandit（静态）+ pip-audit（已知 CVE）
make test-services # 真实依赖：PG/MySQL/Redis/RabbitMQ（需本地起服务）
```

CI 矩阵：Ubuntu / macOS / Windows × Python 3.12，Python 3.13 兼容性任务，package（wheel/sdist + 干净安装）、
security（bandit + pip-audit），以及 sqlite / postgres / mysql 三轮集成 + redis streams / rabbitmq（`.github/workflows/ci.yml`）。
发布流程见 [RELEASING.md](https://github.com/0716gzs/swiftapi-kernel/blob/main/RELEASING.md)，安全报告见 [SECURITY.md](https://github.com/0716gzs/swiftapi-kernel/blob/main/SECURITY.md)。

---

## 使用规范

> 这一节是**约定**，不是教程。生成器、CI、代码评审都按这里执行；违反其中任何一条，PR 会被打回。

### 1. 目录与文件归属

```
<project>/
├── settings.py            # 唯一配置来源（Django 风格）
├── models.py              # 领域模型入口（自动加载 resources/*/model.py）
├── schemas.py             # 跨资源共享的契约
├── service.py             # 跨资源共享的用例
├── api.py                 # 模板自带示例域的路由
├── app.py                 # 装配入口：唯一允许有"接线副作用"的文件
├── endpoints/             # swiftapi new endpoint 产物（单接口，自包含）
└── resources/<entity>/    # swiftapi new resource 产物（一条 CRUD 竖切）
    ├── model.py
    ├── schemas.py
    ├── service.py
    ├── router.py
    └── test_api.py
```

| 文件 | 只做这件事 | 禁止 |
|---|---|---|
| `model.py` | 表结构、索引、约束 | 业务方法、HTTP 概念、手写 DDL |
| `schemas.py` | 校验、序列化、OpenAPI | `import model`、查库校验 |
| `service.py` | 用例编排、事务边界、事件、授权 | `import fastapi`、拼 SQL、`commit()` |
| `router.py` | HTTP 适配、参数绑定、状态码 | 业务分支、数据库访问 |
| `test_api.py` | 断言真实行为 | mock 掉被测对象自己 |

**一个资源一个目录**，不是"一个资源散在 6 个技术目录里"——改一个业务只动一个目录。

### 1.1 两种项目布局

| 命令 | 布局 | 适合 |
|---|---|---|
| `swiftapi new project` | 单域示例（helpdesk：tickets/comments 平铺） | 快速验证、照着改 |
| `swift-api startproject` | Django 风格（`apps/ conf/ common/ logs/ script/ nginx/`） | 真实多应用项目 |

Django 风格的三级路由：

```
<project>/router.py          # 项目级：/api/v1 + 按 app 挂载
  └── apps/<app>/router.py   # 应用级：聚合 api/*.py
        └── api/*.py         # 接口级：每个文件一个 router
```

`swift-api startapp orders` 生成后**自动登记**（写 `APP_DIRS`），不需要改任何既有文件；
`--dir packages` 可放到自定义目录并按同样方式登记。

### 2. 标准开发循环

| # | 做什么 | 命令 | 产出 |
|---|---|---|---|
| 1 | 起项目 | `swiftapi new project shop --path ./services` | 可运行骨架（含 settings/app/迁移说明） |
| 2 | 加一套 CRUD | `swiftapi new resource order --project shop --path ./services` | 6 文件 + 2 个通过的测试 |
| 3 | 改字段 | 编辑 `resources/order/model.py` + `schemas.py` | 契约与表结构同步 |
| 4 | 生成迁移 | `swiftapi db revision --models shop.models -m "add order"` | `migrations/<rev>.py`（目标快照） |
| 5 | 执行迁移 | `swiftapi db upgrade --dir migrations   # 在项目根目录可省略 -s（自动发现 conf/settings.py）` | 表建好（幂等，第二次 0 条） |
| 6 | 跑测试 | `pytest shop/resources/order/test_api.py -q` | 2 passed |
| 7 | 启动验收 | `uvicorn --factory shop.app:create_app --port 8001` | `/docs` 可见新接口 |

**只加一个接口**（不是整套 CRUD）：

```bash
swiftapi new endpoint assign_ticket --project shop --method POST   --route "/orders/{order_id}/assign" --prefix "/orders"
```

生成自包含文件，默认返回 **501**（不是假装成功），实现后即生效，不用改 `app.py`。

### 3. 生成器的边界

| 能生成 | 不能生成（必须人写） |
|---|---|
| 标准 CRUD：增删改查 + 分页 + 软删 + 乐观锁 | 业务规则：状态机、审批流、计价、配额 |
| POST 幂等：`Idempotency-Key` 重放 + 409 冲突 | 分布式事务的跨服务幂等编排 |
| 事件发射（created / updated / deleted） | 跨聚合事务、Saga 补偿 |
| 测试骨架：CRUD 往返 + 跨租户 404 | 边界用例：并发、超时、幂等重放 |
| 迁移文件（目标结构快照） | 数据回填、存量数据修复 |

> 一句话：**生成器保证"结构正确"，不保证"业务正确"。** 生成完先跑测试，再改业务。
>
> 两种布局都支持：`new resource` 默认生成平铺 `resources/`；
> Django 风格加 `--app <app>` 会生成到 `apps/<app>/{model,schema,service,api}/` 并自动登记 `models.py`。
> `new endpoint --app <app>` 用于只加一个接口。

### 4. 硬性规则

| # | 规则 | 为什么 | 违反后果 |
|---|---|---|---|
| 1 | 一个用例一个 `async with uow:`；只有 service 能开事务 | 半个事务是脏数据之母 | 评审打回 |
| 2 | 租户表的查询必须带 `tenant_id`（或用 `current_tenant_id()`） | 漏一次就是跨租户泄漏 | 运行时抛 `TenantRequired` |
| 3 | 事件必须用 `emit()` 写在业务事务里 | 双写不一致无法用重试修复 | 事件丢失/幽灵事件 |
| 4 | 路由不写 SQL、不写业务分支 | 否则事务/授权/审计被绕过 | 评审打回 |
| 5 | Create / Update / Out 三套模型不可复用 | 复用必然泄漏字段 | 评审打回 |
| 6 | 每个接口必须声明 `response_model` | 契约即文档，也是白名单 | 评审打回 |
| 7 | 新表必须走迁移，禁止 `create_all()` | 生产结构不可控 | CI 阻断 |
| 8 | 新接口至少一个 happy path + 一个权限/租户边界测试 | 隔离问题只在测试里能拦住 | 覆盖率门禁 |
| 11 | 所有 POST/PATCH 必须支持 `Idempotency-Key`（生成的资源已内置） | 网络重试/用户双击会造成重复写入 | 重放测试红 |
| 9 | 不引入 Web 框架（fastapi/starlette/flask/django） | 内核自研，错误契约统一 | ruff `banned-api` 阻断 |
| 10 | 配置只从 `Settings` 读，禁止 `os.getenv` | 配置分散 = 线上不可解释 | 评审打回 |

### 5. 命令速查

| 场景 | 命令 |
|---|---|
| 起项目（Django 风格） | `swift-api startproject <name> --dir <dir>` |
| 加应用 | `swift-api startapp <app> [--dir packages]` |
| 起项目（示例模板） | `swiftapi new project <name> --path <dir>` |
| 加 CRUD | `swiftapi new resource <entity> --project <pkg> --path <dir> [--app <app>]` |
| 关闭幂等 | `swiftapi new resource <entity> --project <pkg> --no-idempotency` |
| 加单接口 | `swiftapi new endpoint <name> --project <pkg> --route <path> [--prefix] [--app <app>]` |
| 生成迁移 | `swiftapi db revision --models <pkg>.models -m "msg" --dir migrations` |
| 执行迁移 | `swiftapi db upgrade --dir migrations   # 在项目根目录可省略 -s（自动发现 conf/settings.py） [--dry-run] [--allow-destructive]` |
| 初始化租户库/schema | `swiftapi db upgrade --dir migrations --database-url <url>` / `--tenant-schema <schema>` |
| 迁移历史 | `swiftapi db history` |
| 导出契约 | `swiftapi openapi spec --out openapi.json`（自动发现项目应用，可 `--app <模块>:<工厂>`） |
| 生成前端类型 | `swiftapi openapi ts --out clients/ts/types.ts` |
| 配置自检 | `swiftapi config show` / `swiftapi check` |
| 启动 | `swiftapi run --port 8001`（带端口预检） |

### 6. 提交前检查清单

```bash
ruff check src tests          # 风格与禁用 API
mypy                          # 类型（严格）
pytest                        # 单测 + 集成（生成物也要跑）
swiftapi db revision --models <pkg>.models -m "check" --dir /tmp/m && echo "模型与迁移一致"
```

四条都过再提交。CI 上等价于 `make check`。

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

### 3.1 安全默认值（2026-11-30 审计后）

| 配置 | 默认 | 说明 |
|---|---|---|
| `tenant.trust_header` | `false` | 只有网关会剥离客户端头时才可开启；生产还需显式 `allow_trust_header_in_prod=true` |
| `security.csrf_secret` | 未设 | 未设时回退 `jwt_private_key`；生产两者都缺 → 启动失败 |
| 限流键 | 已解析租户/主体/IP | 不读原始 `X-Tenant-Id`；缓存关闭时用进程内计数 |
| CSV 导出 | 中和公式 | `= + - @` 开头加单引号 |
| 幂等并发 | 409 重试 | 不返回 500，不重复写 |
| 上传 | `save_upload()` | 文件名净化 + 随机名 + resolve 校验 + 大小/类型限制 |
| 出站 | `OutboundClient` 默认禁内网 | 拦截 localhost/私网/链路本地/元数据/非 http(s) |
| 排序参数 | 列白名单 | 非法字段返回 422，不进入 SQL |
| multipart | `save_upload()` 直接吃 | part 数/单 part/总量三重上限，文件名净化 |
| 大文件 | `save_upload(streaming=True)` | 分块写临时文件，扫描通过才原子改名 |
| 流式 multipart | 默认 | 边收边解析，boundary 跨 chunk 也安全 |
| 配置一致性 | 启动告警 | `uploads.max_bytes > server.max_request_body_bytes` 会提示 |
| 扫描超时 | `scan_timeout_s` | 超时按拒绝处理（422），不留临时文件 |
| 病毒扫描 | `scanner=` 钩子 | 抛异常即拒绝（422 `UPLOAD_REJECTED`），不留残file |
| 出站白名单 | `outbound.allowed_hosts` | 配置化，不用改代码 |
| 审计防篡改 | `swiftapi audit verify` | 哈希链，改/删任意一行都能定位 |

完整报告：audit-2026-11-30、
audit-2026-12-01（自审，非第三方）。

### 4. 可观测性（`core/observability`）

**日志四路分流**（`log_to_file=true` 时写入 `log_dir`，默认 `logs/`）：

| 文件 | 内容 | 谁写入 |
|---|---|---|
| `access.log` | 每个请求：method/path/route/status/duration/trace_id | `AccessLogMiddleware` |
| `crud.log` | 数据写入：create/update/soft_delete/delete + model/id/tenant | `CRUDBase` |
| `sql.log` | 执行的 SQL：语句/耗时/行数/方言（**不含参数值**） | `log_sql=true` 时由 engine 事件写入 |
| `error.log` | 仅 ERROR 及以上（含堆栈） | 全局异常处理器 |
| `app.log` | 其余应用日志（排除上面三类与 uvicorn） | 业务代码 |

```python
"observability": {
    "log_to_file": True, "log_dir": "logs",
    "log_max_bytes": 10 * 1024 * 1024, "log_backup_count": 5,
    "log_format": "console",   # 控制台人读；落盘始终 JSON
    "log_sql": True,           # SQL 日志（公共开关，默认关）
}
```

```bash
tail -f logs/error.log                       # 只看错误
jq 'select(.status>=500)' logs/access.log    # 只看 5xx
grep '"crud.create"' logs/crud.log | tail    # 追某类写入
jq 'select(.duration_ms>100)' logs/sql.log   # 慢 SQL（阈值自行调整）
```

轮转按大小（默认 10MB × 5 份），目录不可写时自动退回控制台、不影响服务启动。

**归档**：每 `log_archive_interval_days`（默认 7）天把 `logs/*.log*` 压成
`<log_archive_dir>/YYYYmmddHHMMSS.zip`，成功后删除原文件，状态记在 `logs/.last_archive`。

```bash
swiftapi logs status            # 看目录/上次归档/是否到期
swiftapi logs archive           # 到期才执行
swiftapi logs archive --force   # 立即归档
```

**请求体采样**（`log_request_body`，默认关）：按比例采样，落盘前脱敏
（`password/token/email/phone/id_card` 等字段整体替换，手机号/身份证/邮箱走正则），
超过 `log_request_body_max_chars` 截断并标 `truncated`。

业务字段用 `log_mask_keys` 补充（大小写不敏感，叠加在内置列表上）：

```python
"log_mask_keys": ["身份证号", "bankAccount", "passport_no"],
```

**写入预算**：`log_request_body_max_per_minute`（**集群口径**，默认 600，0=不限）。
多副本时按 `log_request_body_replicas` 均摊（每副本至少 1 条/分钟），窗口起点随机错峰；
该分钟首次超限打一条 `http.body.budget_exceeded` 警告。

> 为什么不精确：跨副本精确计数要么上 Redis（给日志加外部依赖），要么做分布式令牌桶（复杂度不成比例）。
> 均摊是近似——留 10~20% 余量即可，日志不是计费。

```bash
swiftapi logs estimate --qps 1000                 # 单副本
swiftapi logs estimate --qps 3000 --replicas 3    # 三副本：每副本 3.33 条/秒
# 理论条/秒 150 → 集群预算 10 → 实际 10 条/秒 = 864,000 条/天 ≈ 330 MB/天（会截断）
```

上线前用这条命令核对：**理论采样量 > 预算** 时，要么调大预算，要么降低采样比例。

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
- `/admin`：服务端渲染的运维后台，**账号登录 + 动态模型浏览 + 日志 + 监控**：
  - 账号体系：`platform.admin_user`（scrypt 口令、角色 admin/运营/只读、失败锁定、Cookie 会话）；
  - 模型注册即用：注册进 `app.state.admin_registry` 后，左侧导航自动出现该模型，
    右侧列表直接读数据库真实数据（列名/类型/主键从 ORM 元数据推导，支持 UUID/int/str 主键）；
  - 列表页「＋ 新增」按 `form_schema` 字段白名单建记录；点行进入详情编辑，保存落审计；
  - 写操作落 `platform.admin_audit`（before/after diff + 哈希链），登录/失败登录/登出也记审计；
  - `/admin/monitor` 健康检查 + RED 指标 + 数据库探活；`/admin/logs` 查看落盘日志。

首个账号（Web 无注册入口，避免自我提权）：

```bash
swiftapi admin create-user -u admin -p '改成强口令' --role admin -s myproject.settings
swiftapi admin list-users -s myproject.settings
```

> 后台 Cookie 为 HttpOnly + SameSite=Lax + HMAC 签名，生产自动加 Secure；
> 禁用账号/改密会 +1 `session_epoch`，已签发会话立即失效。

登录防护分两层：**按账号**失败锁定（`login_max_attempts` / `lockout_s`）+ **按来源 IP** 节流
（`login_ip_max_attempts` / `login_ip_window_s` / `login_ip_block_s`，IP 只存哈希）。
失败文案统一为"用户名或口令不正确"，不区分不存在/停用/锁定，避免账号枚举。
审计表 `seq` 有唯一索引，并发写入撞号会 savepoint 重试。
失败页会显示"本网络近期失败 N 次，再失败 M 次将临时受限"（**IP 维度**，不泄露账号是否存在）。

节流表**默认由进程内定时任务清理**（`throttle_prune_enabled`，每 6 小时一次；启动时补一次）。
不想用内置调度也可以改用 CLI + cron：

```bash
swiftapi admin prune-throttle --older-than-hours 24 --dry-run   # 先看数量
swiftapi admin prune-throttle --older-than-hours 24 -s app.conf.settings

# crontab
0 3 * * * cd /srv/app && swiftapi admin prune-throttle -s app.conf.settings >> logs/cron.log 2>&1
```

### 12. 迁移引擎（`swiftapi db`）

模型是唯一真相，迁移文件只存**目标结构快照**，执行时按当前库 diff 生成 DDL——同一份迁移可在三种方言上跑。

```bash
swiftapi db revision --models myproject.models -m "create order"
swiftapi db upgrade --dir migrations   # 在项目根目录可省略 -s（自动发现 conf/settings.py） --dry-run    # 先看 SQL
swiftapi db upgrade --dir migrations   # 在项目根目录可省略 -s（自动发现 conf/settings.py）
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

## 工程门禁（规则如何被强制）

§4 的规则不是口号——下表是"谁在拦你"：

| 规则 | 拦截手段 |
|---|---|
| 禁止引入 Web 框架（fastapi / starlette / flask / django） | ruff `banned-api` + import-linter |
| 业务模型只能用 `swiftapi.db.BaseModel` / `TenantScopedModel` | ruff `banned-api`（拦 `DeclarativeBase`） |
| 校验模型只能用 `StrictModel` / `OutModel` | ruff `banned-api`（拦 `pydantic.BaseModel`） |
| `core` / `config` 不得依赖业务模块 | import-linter |
| 公共 API 无 `Any` | mypy `--strict` |
| 覆盖率 ≥ 85% | pytest-cov（当前 87.3%，不含脚手架模板） |
| 生成物必须能编译/能跑 | `compileall` + 元测试（`test_new_resource.py`） |

---

## 常见问题

**`address already in use`（端口被占用）**

```bash
lsof -tiTCP:8000 -sTCP:LISTEN | xargs kill   # 看是谁占着
swiftapi run --port 8001                     # 或直接换端口
```

> 注意：uvicorn 会先跑 lifespan 再绑端口，所以日志里会先看到 `app.started` 再报 bind 失败——
> 这不是"启动成功后又崩溃"。`swiftapi run` 已内置端口预检并打印占用者 PID。

## 脚手架

| 命令 | 产物 |
|---|---|
| `swift-api startproject <name>` | Django 风格骨架：apps/conf/common/logs/script/nginx + 三级路由 |
| `swift-api startapp <app>` | 应用骨架：api/crud/model/schema/service + router.py（自动挂载） |
| `swiftapi new project <name>` | 可运行示例项目（settings / app / models / 迁移说明） |
| `swiftapi new resource <entity>` | CRUD 竖切六件套 + 3 个通过的测试（`--app` 生成到应用内） |
| `swiftapi new endpoint <name>` | 单接口自包含文件（默认 501） |

完整流程与硬性规则见上方 [使用规范](#使用规范)；本地开发另见 `docs/guide/add-endpoint.md`（不随公开仓库分发）。

## 用框架写一个真实项目（可行性验证）

`examples/helpdesk`（工单系统，8 文件 / ~420 行）覆盖：租户表 + 平台表、五层结构、Outbox 事件、后台、文档、迁移。

完整业务服务见 [`services/mall`](https://github.com/0716gzs/swiftapi-kernel/tree/main/services/mall/README.md)（商品 + 订单）：服务端计价、库存防超卖、订单状态机、HTTP 幂等、乐观锁、租户隔离、Outbox 自动中继、后台与 12 个业务测试；
压测基线（PG 1000 RPS 读 p95 5.35ms / 50 RPS 写 p95 8.11ms，SQLite 拐点）见
mall-load-2026-12-01。

```bash
pytest tests/e2e -q        # 8 步完整旅程
```

验证报告与发现的 6 个真实问题见本地 `docs/ops/feasibility-helpdesk.md`（不随公开仓库分发）。

## 实测与定容（k6，2026-11-29）

```
1500 RPS → p50 0.50ms · p95 1.18ms · 0 错误
3000 RPS → p50 0.32ms · p95 7.42ms · 0 错误
5000 RPS → p50 0.58ms · p95 52.97ms
```

**保守定容：1000 RPS/实例**（观测安全点 1500 RPS @ p99≈2ms，预留 33% 余量）。
压测期间宿主机 load average 8，高 RPS 段有噪声；4000 RPS 目标需独立压测机复测。

故障演练（toxiproxy）：DB 断连 / Redis 超时 / 下游 100% 失败 **4/4 通过**，见 演练报告。

## 能力边界（写死，不是 TODO）

完整矩阵见 能力矩阵。

- **多租户支持 row / schema / database 三种策略**：row 共享库；schema（PostgreSQL）每租户一个 schema；database 每租户一个库；
- `hybrid` 未实现，启动即拒绝；物理隔离的 platform 表/中继按租户运行的边界见能力矩阵；
- 分页只有 offset，深翻页需业务键；
- SQLite 删列/改约束不支持，需手写 batch 迁移；
- Mongo 缓存/文档后端未实现；OTel 导出未实现（`otel_enabled=true` 启动即拒绝）；
- Outbox 为至少一次投递，不提供分布式事务/Saga；
- 前端产物只到 TS 类型，不含 SDK。

---

## License

Apache-2.0
