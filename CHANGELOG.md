# Changelog

> 发版时把下面的「Unreleased」改成对应版本号，并写明日期。

## 0.1.1（2026-12-01）

- 依赖清单：提交 `uv.lock`，`requirements.txt` 按 `uv.lock` 重新导出（修正旧包名、补平台标记），
  新增 `requirements-dev.txt`；`make req` 一键重生成；
- 文档：README「从 0 到 1」补充依赖清单说明，修正指向本地 `docs/` 的失效路径；
  RELEASING 修正 PyPI 发行名（`swiftapi-kernel`）与仓库名；
- CI：publish 工作流 tag 步骤补齐 bot 身份（`git config user.name/email`），修复打 tag 失败；
- 文档准确性：SECURITY 修正「schema/database 物理隔离被拒绝」的过时描述（实际已实现，
  仅 `hybrid` 拒绝），并修正指向本地 `docs/` 的失效链接；
- 体验：README 增加 PyPI / Python / CI / License / Typed 徽章；新增 `make bump V=x.y.z`
  一键改版本号；CHANGELOG 修正 `release.yml` → `publish.yml`；
- 元数据：PyPI 分类器补全（Web Environment / AsyncIO / OS Independent / Topic 等）；
- 文档重构：README 精简为「使用介绍 + 快速上手」；完整使用规范/硬性规则迁至本地
  `docs/使用注意文档.md`；新增本地 `docs/发布文档.md`（详细发布流程）与仓库根 `AGENTS.md`
  （AI 代理索引与硬约束）；
- 测试：`test_package_lazy_attributes` 不再硬编码版本号，改为从 `version.py` 读取，
  避免每次发版被发布门禁（`pytest tests/unit`）阻断。

## 0.1.0

首个可安装版本（PyPI 预览）。

### 内核

- 自研 ASGI 微框架：路由、参数绑定、problem+json 错误契约、OpenAPI 3.1、纯 ASGI 中间件；
- 统一 `Settings`（Django 风格模块 + 环境变量 + `.env`），启动期校验非法组合；
- 显式 DI 容器（singleton / request / transient，启动期依赖图校验）；
- 数据层：`BaseModel` / `TenantScopedModel`、`CRUDBase`（分页/过滤/排序/软删/乐观锁）、
  `UnitOfWork`（一用例一事务）、迁移引擎（目标快照 + 方言 DDL）；
- 多租户：row / schema（PostgreSQL）/ database（PG/MySQL/SQLite 文件）三种策略；
  JWT / path / subdomain / header 解析，查询级自动注入租户条件；
  `db upgrade --tenant-schema` / `--database-url` 初始化物理隔离租户；
- 韧性：出站客户端（SSRF 防护 + 舱壁/熔断/重试）、缓存、限流、JWT、Outbox + 中继 + 消费幂等；
- 运维面：`/livez` `/readyz` `/metrics`、四路日志、日志归档、管理后台、审计哈希链、TS 类型生成。

### 脚手架

- `swift-api startproject / startapp`（Django 三级路由）；
- `swiftapi new project / resource / endpoint`（平铺资源竖切与单接口）；
- `new endpoint --app` 支持生成到 Django 风格的 `apps/<app>/api/`；
- 两种项目布局均可从项目根目录直接执行 `swiftapi run` / `db` / `openapi`。

### 修复（本版本收尾）

- 移除 `starlette` 残留导入，恢复"零 Web 框架依赖"；
- 补全基础依赖 `httpx` / `aiosqlite` / `uvicorn`，`pip install` 后开箱可运行；
- `swiftapi run` 与 `openapi spec/ts` 自动发现项目应用，不再导出内核空契约；
- 两种项目布局（`new project` 平铺 / `startproject` Django）都能在项目根执行 CLI；
- Outbox 中继接入 lifespan（`messaging.outbox_relay_enabled`）；
- Outbox 多副本安全：PG/MySQL `SKIP LOCKED` + 租约 CAS claim；崩溃后最多等一个租约；
- 日志归档改为原地截断，避免删除正在写入的 inode；
- `CRUDBase.update` 真正执行 `WHERE version = ?` 乐观锁，冲突返回 409；
- **迁移跨方言修复**：迁移文件存方言无关的 `type_key`，执行时按目标方言编译
  （修复 SQLite 生成的迁移在 PostgreSQL 上创建 `CHAR(32)` / `DATETIME` 导致失败）；
- `new resource --app` 生成到 Django 风格 `apps/<app>/{model,schema,service,api}` 并自动登记 `models.py`；
- `swiftapi check` 构建项目应用并生成 OpenAPI，路由 import 错误在 check 阶段暴露；
- sdist 白名单化（不再打包 `.venv` / 本地数据库），补充 `py.typed` 与 PEP 639 许可证元数据；
- 生产环境禁止 `tenant.trust_header=true`，除非显式确认 `allow_trust_header_in_prod`；
- `schema` / `database` 物理隔离落地（租户路由 + search_path/独立库 + 迁移入口）；
- 生产环境默认禁止 SQLite（`allow_sqlite_in_prod` 可显式豁免）；
- 默认监听地址改为 `127.0.0.1`，公网部署需显式 `0.0.0.0`；
- 安全门禁：`bandit -ll` + `pip-audit`（CI security job / `make audit`）；
- 发布工程：`publish.yml`（Trusted Publishing 可选）、`SECURITY.md`、`RELEASING.md`、
  CI 覆盖 Ubuntu/macOS/Windows + Python 3.12/3.13 + wheel/sdist 干净安装。

### 后台（本版本修复）

- 修复模型列表「显示全部列 / 仅看注册字段」切换后切不回来（`cols=all` 参数没被移除）；
- 模型列表新增「＋ 新增」：按 `create_schema`（未配置回退 `form_schema`）字段白名单渲染表单并校验，
  写入审计、租户隔离、自增/UUID 主键交由框架生成；新增 `admin:create` 权限（管理员/运营默认拥有）；
- 列表整行可点击进入详情，详情页用同一套表单映射（布尔下拉、数值输入、多行文本）编辑并落审计；
- 审计 diff 统一 JSON 序列化（UUID / 时间 / 枚举 / Decimal），修复新增租户模型时审计写入 500。
