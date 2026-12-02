# SwiftAPI

[![PyPI](https://img.shields.io/pypi/v/swiftapi-kernel?color=blue)](https://pypi.org/project/swiftapi-kernel/)
[![Python](https://img.shields.io/pypi/pyversions/swiftapi-kernel)](https://pypi.org/project/swiftapi-kernel/)
[![CI](https://github.com/0716gzs/swiftapi-kernel/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/0716gzs/swiftapi-kernel/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](https://github.com/0716gzs/swiftapi-kernel/blob/main/LICENSE)
[![Typed](https://img.shields.io/badge/typing-py.typed-blue)](https://github.com/0716gzs/swiftapi-kernel/blob/main/src/swiftapi/py.typed)

**异步微服务工程内核** —— **不依赖任何 Web 框架**（无 FastAPI / Starlette / Django / Flask），自研 ASGI 微框架 + Pydantic 契约，补齐「从 hello world 到能上生产」之间那段没人愿意写、但每个团队都要重写一遍的代码。

不是又一个 Web 框架，而是**内核 + 强约定 + 生成器**：显式依赖注入、用例层事务边界、RFC 9457 错误契约、可插拔后端、多方言数据层、双基类模型层、SaaS 多租户、Outbox、管理后台。

> 安装包名是 `swiftapi-kernel`，import 包名与 CLI 命令是 `swiftapi`。当前 **0.1.5（Beta）**，Python ≥ 3.12。

---

## 为什么选它

| | |
|---|---|
| **零 Web 框架依赖** | 路由 / 参数绑定 / 中间件 / OpenAPI 全部自研（约 1.5k 行），依赖面收敛到 Pydantic + SQLAlchemy；ruff `banned-api` 强制拦截 fastapi / starlette / flask / django |
| **强约定，不靠自觉** | 一个用例一个事务、租户查询 fail-closed、事件写在业务事务内；ruff + mypy --strict + import-linter + 覆盖率把规则变成 CI 门禁 |
| **生成器产出可运行结构** | `new project` / `new resource` / `new endpoint` 直接生成五层竖切 + 迁移 + 测试：结构正确，业务自己写 |

## 能力一览

| 层 | 能力 |
|---|---|
| ASGI 内核 | App / Router / 参数绑定 / problem+json / OpenAPI 3.1 / 纯 ASGI 中间件 / 安全头 |
| 配置 | 单一 `Settings`（Django 风格模块 + 环境变量 + `.env`），启动期组合校验，非法组合拒绝启动 |
| DI | 三作用域容器（singleton / request / transient），启动期依赖图、循环、作用域倒挂校验 |
| 数据层 | `BaseModel` / `TenantScopedModel`、`CRUDBase`、`UnitOfWork`、迁移引擎，SQLite / PostgreSQL / MySQL |
| 多租户 | row / schema / database 三种策略；JWT / header / path / subdomain 解析；查询级自动过滤 |
| 韧性 | 出站客户端（SSRF 防护 + 舱壁 + 熔断 + 重试）、限流、JWT、Outbox + 中继 + 幂等、Redis Streams、RabbitMQ |
| 运维面 | 四路日志 + 归档、Prometheus 指标、`/livez` `/readyz`、管理后台、审计哈希链、TS 类型生成 |

## 安装

推荐用 **uv tool**（或 pipx）装 CLI：隔离环境，命令直接落到 `~/.local/bin`，装完就能用。

```bash
uv tool install swiftapi-kernel    # 或：pipx install swiftapi-kernel
swiftapi version                   # → swiftapi 0.1.5
```

习惯用 pip 也行 —— 装进已激活的虚拟环境即可：

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install swiftapi-kernel
```

> **装完却提示 `command not found: swiftapi`？**
> pip 只会把命令写到"当前环境 / 用户"的 bin 目录（`~/Library/Python/3.12/bin`、`~/.local/bin`、
> `.venv/bin` …），而该目录不一定在 `PATH` 上。任选其一即可：
>
> ```bash
> python -m swiftapi version                          # 兜底入口：不依赖 PATH
> export PATH="$(python3 -m site --user-base)/bin:$PATH"   # 把脚本目录加进 PATH（写进 ~/.zshrc 永久生效）
> uv tool install swiftapi-kernel                     # 或改用隔离安装，命令自动进 ~/.local/bin
> ```

默认依赖已包含 **SQLite 驱动 + uvicorn + httpx**，装完即可跑通全流程。按需加后端（只改配置，不改代码）：

```bash
pip install "swiftapi-kernel[postgres]"   # asyncpg
pip install "swiftapi-kernel[mysql]"      # asyncmy
pip install "swiftapi-kernel[cache]"      # redis
pip install "swiftapi-kernel[rabbitmq]"   # aio-pika
```

从源码开发：

```bash
uv venv --python 3.12 .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
uv pip install -e ".[dev]"
make dev
```

## 快速上手（5 分钟）

```bash
# 1) 创建项目（在当前目录生成 myservice/）
swiftapi new project myservice --path .
cd myservice

# 2) 生成迁移并建表（默认 SQLite，开箱即用）
swiftapi db revision --models myservice.models -m init --dir migrations
swiftapi db upgrade --dir migrations

# 3) 启动自检：真正 import 项目并生成 OpenAPI，路由/依赖/配置问题先在这里暴露
swiftapi check

# 4) 启动（开发模式，自动重载）
python main.py --reload          # 或：swiftapi run --reload --port 8001
```

生成的是「项目骨架 + 一个能跑的示例应用」：

```
myservice/
├── main.py                # create_app() + 本地启动
├── models.py              # 迁移入口（导入各 app 的模型）
├── core/settings.py       # 唯一配置来源
├── database/db.py         # 事务依赖 Uow
├── common/  middleware/  utils/  log/  tests/
└── apps/
    ├── router.py          # /api/v1 + 按 app 名挂载（自动扫描）
    └── admin/             # 示例应用：用户 / 登录 / 验证码
        ├── router.py
        ├── api/  schema/  service/  crud/  model/
```

启动后：

| 地址 | 期望 |
|---|---|
| `http://127.0.0.1:8000/livez` | `{"status":"ok"}` |
| `http://127.0.0.1:8000/readyz` | 各依赖健康状态 |
| `http://127.0.0.1:8000/version` | 名称 / 版本 / 环境 |
| `http://127.0.0.1:8000/docs` | 文档页（`docs.enabled=true`） |
| `http://127.0.0.1:8000/metrics` | Prometheus 指标 |
| `http://127.0.0.1:8000/openapi.json` | OpenAPI 3.1 契约 |

配置在 `myservice/core/settings.py`，换数据库只改 `database.url` 一行：

```python
settings = {
    "app": {"name": "myservice", "env": "dev"},
    "database": {"url": "sqlite+aiosqlite:///./myservice.db"},   # 换 PG/MySQL 只改这行
    "tenant": {"enabled": True, "resolver": ["jwt", "header"], "default_slug": "acme"},
    "security": {
        "jwt_algorithm": "HS256",
        "jwt_private_key": "myservice-dev-secret-please-rotate-32",
        "allow_insecure": True,          # 仅开发；prod 强制 RS256
    },
    "docs": {"enabled": True, "title": "myservice API"},
    "observability": {"log_level": "INFO", "log_format": "console"},
}
```

### 加第一个业务能力

```bash
# 在项目根目录（myservice/）执行：新增一个 app
swiftapi startapp orders          # → apps/orders：五层 + 一条能跑的 CRUD（/api/v1/orders）

# 往这个 app 里加一条 CRUD 竖切（--path 是项目包的父目录）
swiftapi new resource order --project myservice --app orders --path ..
swiftapi db revision --models myservice.models -m "add order" --dir migrations
swiftapi db upgrade --dir migrations
pytest apps/orders/test_order.py -q      # 需先 pip install pytest
```

不想建 app、只要一条自包含资源，也可以 `swiftapi new resource order --project myservice --path ..`，
产物在 `resources/order/`。

生成器产出 `model / schemas / service / router / test_api` 五件套（默认带分页、软删、乐观锁、
`Idempotency-Key` 幂等和 2 个通过的测试）。只加一个接口用：

```bash
swiftapi new endpoint assign_ticket --project myservice --method POST
```

## 常用命令

| 场景 | 命令 |
|---|---|
| 版本 | `swiftapi version` |
| 生效配置 + 来源 | `swiftapi config show` |
| 启动自检 | `swiftapi check` |
| 启动 | `swiftapi run --port 8000`（带端口预检） |
| 起项目 | `swiftapi new project <name> --path <dir>`（等价 `startproject`） |
| 加应用 | `swiftapi startapp <app>`（建到 `apps/`，自动创建目录 + 初始 CRUD 模板） |
| 加 CRUD | `swiftapi new resource <entity> --project <pkg>` |
| 加单接口 | `swiftapi new endpoint <name> --project <pkg> --method POST` |
| 生成迁移 | `swiftapi db revision --models <pkg>.models -m "msg" --dir migrations` |
| 执行迁移 | `swiftapi db upgrade --dir migrations [--dry-run]` |
| 建超级管理员 | `swiftapi createsuperadmin`（交互：用户名 / 密码 / 邮箱，两者唯一） |
| 找回口令 | `swiftapi retrieve_pwd <email>`（邮箱校验 + 两次新密码） |
| 删超级管理员 | `swiftapi deletesuperadmin`（用户名 + 邮箱 + yes 确认） |
| 导出契约 | `swiftapi openapi spec --out openapi.json` |
| 生成 TS 类型 | `swiftapi openapi ts --out clients/ts/types.ts` |

## 项目结构

```
<project>/
├── main.py                  # 装配入口 create_app() + 本地启动
├── models.py                # 迁移入口（导入即注册）
├── core/settings.py         # 唯一配置来源
├── database/db.py           # 事务依赖 Uow
├── common/                  # 跨 app 复用的契约/工具
├── middleware/              # 项目级 ASGI 中间件
├── utils/                   # 无状态工具（口令哈希等）
├── log/  tests/
├── apps/
│   ├── router.py            # 项目级路由：/api/v1 + 按 app 名挂载
│   └── <app>/               # 一个 app = api/schema/service/crud/model
├── endpoints/               # new endpoint 产物（单接口，自包含）
└── resources/<entity>/      # new resource 产物（一条 CRUD 竖切）
    ├── model.py  schemas.py  service.py  router.py  test_api.py
```

## 质量门禁

```bash
make check     # ruff + mypy --strict + import-linter + pytest（含 services/mall）
make cov       # 覆盖率（门槛 85%）
make audit     # bandit + pip-audit
```

CI 矩阵：Ubuntu / macOS / Windows × Python 3.12，Python 3.13 兼容性，SQLite / PostgreSQL / MySQL
三轮集成，Redis Streams / RabbitMQ，wheel/sdist 干净安装冒烟。

## 文档

> 以下文档在本地维护，不随公开仓库分发（`.gitignore` 已忽略 `docs/`）。

- 完整使用规范、硬性规则、能力说明与实测数据：`docs/使用注意文档.md`
- 发布流程（详细版）：`docs/发布文档.md`
- 安全策略：`docs/安全策略.md`
- 变更记录：`docs/变更记录.md`
- 开发约定（面向贡献者与 AI 代理）：`AGENTS.md`

## License

Apache-2.0
