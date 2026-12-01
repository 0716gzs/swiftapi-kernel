# AGENTS.md

> 面向 AI 编码代理（以及新加入的开发者）的项目说明书。**先读本文，再动代码。**
> 本文件是仓库内的“索引 + 硬约束”，详细内容在 `docs/` 下（本地维护，不随仓库分发）。

## 1. 项目身份

| 项 | 值 |
|---|---|
| 仓库 | <https://github.com/0716gzs/swiftapi-kernel> |
| PyPI 发行名 | `swiftapi-kernel` |
| import 包名 / CLI | `swiftapi` / `swiftapi`（别名 `swift-api`） |
| 版本唯一来源 | `src/swiftapi/version.py` 的 `__version__`（当前 `0.1.0`） |
| 技术栈 | Python ≥ 3.12、Pydantic v2、SQLAlchemy 2（async）、自研 ASGI、orjson、structlog、Typer |
| 质量门禁 | ruff + mypy --strict + import-linter + pytest（覆盖率 ≥ 85%） |

## 2. 必读文档（@ 引入）

| 文档 | 什么时候读 |
|---|---|
| @docs/使用注意文档.md | **改业务代码前必读**：完整使用规范、目录归属、硬性规则、能力说明、实测数据（README 完整版） |
| @docs/发布文档.md | **发版前必读**：发布流程、CI 判定、故障排查、凭据轮换、回滚 |
| @README.md | 对外介绍与 5 分钟快速上手 |
| @RELEASING.md | 公开发布速查（与 `docs/发布文档.md` 对应） |
| @SECURITY.md | 安全边界、漏洞报告方式 |
| @CHANGELOG.md | 变更记录；发版时把 `Unreleased` 改成版本号 |

> `docs/` 被 `.gitignore` 忽略（`/docs/`），只在本机存在；**不要**把其中的内容提交到仓库，
> 也不要把 README 里“本地 docs/”的说明改成可点击的仓库链接。

## 3. 硬性规则（违反即打回）

1. **禁止引入 Web 框架**：fastapi / starlette / flask / django —— ruff `banned-api` 会直接拦截。
2. 校验模型只用 `swiftapi.validation.StrictModel`；ORM 基类只用 `swiftapi.db.BaseModel` / `TenantScopedModel`。
3. **一个用例一个 `async with uow:`**，事务边界只在 service 层；路由里不写 SQL、不写业务分支。
4. 租户表查询必须带 `tenant_id`（或用 `current_tenant_id()`），否则运行时抛 `TenantRequired`。
5. 事件必须用 `emit()` 写在业务事务里，不要事务外补发。
6. Create / Update / Out 三套模型不可复用；每个接口必须声明 `response_model`。
7. 新表必须走迁移，**禁止 `create_all()`**；模型改动后必须生成迁移并提交。
8. POST / PATCH 必须支持 `Idempotency-Key`（生成器产物已内置）。
9. 配置只从 `Settings` 读，禁止 `os.getenv`；密钥用 `SecretStr`。
10. `core` / `config` 不得依赖 `modules`（import-linter 强制）。

## 4. 常用命令

```bash
make install     # uv pip install -e ".[dev]"
make dev         # 开发模式启动（自动重载）
make test        # 单元 + 集成测试
make cov         # 覆盖率（门槛 85%）
make lint        # ruff
make type        # mypy --strict
make arch        # import-linter
make audit       # bandit + pip-audit
make check       # lint + type + arch + test（提交前必跑）
make req         # 从 uv.lock 重新导出 requirements.txt / requirements-dev.txt
make bump        # 改版本号：make bump V=0.1.1
```

## 5. 目录地图

```
src/swiftapi/
├── app/            # factory（唯一装配入口）/ lifespan / routers
├── config/         # 统一 Settings + 环境差异 + 常量
├── core/
│   ├── container.py        # DI 容器（三作用域 + 启动校验）
│   ├── http/               # 自研 ASGI（app/routing/params/request/responses/openapi）
│   ├── errors/             # 错误码 / problem+json
│   ├── http/middleware/    # 纯 ASGI 中间件
│   ├── db/                 # BaseModel / TenantScopedModel / CRUD / UoW / 迁移 / 多租户
│   └── observability/      # context / logging / metrics
├── modules/        # 业务模块（api/schema/model/crud/service 五层）
├── db.py           # 公共模型 API（业务只从这里导入基类）
└── cli/            # swiftapi 命令行
tests/              # unit（不连网/不连库） + integration + e2e + security + perf
examples/helpdesk   # 最小五层示例
services/mall       # 完整业务服务（商品 + 订单），也是集成测试对象
```

## 6. 改代码的标准流程

1. 优先用生成器：`swiftapi new resource` / `new endpoint`，不要手写样板；
2. 改模型 → `swiftapi db revision --models <pkg>.models -m "msg" --dir migrations` → `db upgrade`；
3. 补测试（happy path + 权限/租户边界），跑 `pytest <生成的 test_api.py>`；
4. 提交前 `make check`；改依赖后 `make req` 并提交 `uv.lock` / requirements；
5. 文档：行为变化写进 `CHANGELOG.md`；README 只放介绍与快速上手，详细规范写进 `docs/使用注意文档.md`。

## 7. 发版（不要手打包、不要手动上传）

```bash
make bump V=0.1.1          # 只改 version.py
# 更新 CHANGELOG：Unreleased → 0.1.1
git add -A && git commit -m "release: 0.1.1" && git push origin main
```

push 到 `main` 且 `version.py` / `pyproject.toml` 变化时，`publish.yml` 自动完成：
版本判定 → 质量门禁 → 构建校验 → 上传 PyPI → 打 tag + 建 Release。
**只改业务代码不会发版。** 细节与故障排查见 @docs/发布文档.md。

## 8. 禁止提交 / 禁止触碰

| 路径 | 原因 |
|---|---|
| `.account.txt` | PyPI / GitHub 凭据，已 gitignore |
| `docs/` | 本地文档，已 gitignore |
| `.venv/`、`logs/`、`*.db`、`dist/` | 本地环境与生成物 |
| `pyproject.toml` 的 `name` | 发行名已定，改名前先看 @docs/发布文档.md |

## 9. 文档维护约定

- `README.md`：使用介绍 + 快速上手（对外、会进 PyPI 描述）；
- `docs/使用注意文档.md`：完整使用规范/硬性规则/能力说明（本地，README 的完整版）；
- `docs/发布文档.md`：详细发布流程（本地）；`RELEASING.md`：公开速查版；
- 两边内容冲突时，以 **`docs/使用注意文档.md` / `docs/发布文档.md`** 为准，并同步更新公开版。
