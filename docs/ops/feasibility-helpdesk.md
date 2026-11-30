# 框架可用性验证：用 SwiftAPI 写一个真实小项目

| 项 | 内容 |
|---|---|
| 目的 | 以"外部开发者"身份写一个完整服务，验证内核是否**真的能用来做业务**，而不是只在自己的单测里成立 |
| 项目 | `examples/helpdesk`：工单系统（建单 / 评论 / 关单 / 事件审计 / 后台 / 文档） |
| 规模 | 8 个文件、约 420 行（含注释），不含框架代码 |
| 验收 | `tests/e2e/test_helpdesk_journey.py`：2 个用例、8 步完整旅程，**全部通过** |

## 1. 走通的链路

```
settings 模块 → 模型（租户表/平台表/审计表）
    → 用例（UoW 事务 + 权限 + Outbox 事件）
    → 路由（JWT 租户 claim + 限流 + 统一错误）
    → 事件中继 → 消费者 → 审计表
    → 管理后台 → 文档页 → 迁移
```

e2e 断言覆盖：

| 步骤 | 断言 |
|---|---|
| 建单 | 201，`status=open` |
| 列表/详情 | `total=1`，200 |
| 客户评论 | 201（`customer` 角色有 `helpdesk:comment`） |
| 客户关单 | **403 PERMISSION_DENIED** |
| 客服关单 | 200，`status=closed` |
| 事件投递 | 中继投递 ≥3 条，审计表恰好 3 种事件 |
| 后台 | `/admin/tickets` 200，能看到主题 |
| 文档 | `/docs` 含 `tickets.create_ticket` |
| 跨租户 | acme 的单在 beta 下 404、列表 0 条 |

## 2. 写这个项目时踩到的坑（已修）

写示例的过程本身就是最好的可用性测试——下面 6 个问题都是**真实写业务代码时才暴露**的，不是造出来的。

| # | 问题 | 严重度 | 现象 | 修复 |
|---|---|---|---|---|
| F1 | `import swiftapi` 有副作用 | **P0** | 只导入自己的 models，迁移里却多出 `users.user`、`platform.admin_audit`——**每个项目的 schema 都被内核示例表污染** | `__init__.py` 改为 PEP 562 懒加载（PEP 8 级的基本要求，之前违反了） |
| F2 | CLI 无法导入项目模块 | **P0** | `swiftapi db revision --models myapp.models` → `No module named 'myapp'`（cwd 不在 `sys.path`） | CLI 启动时插入 `os.getcwd()`（同 Django `manage.py`） |
| F3 | 工厂硬编码示例模块 | P1 | 任何项目都会挂上 `users` 路由，想去掉只能改内核 | `build_app(include_builtin_modules=False)` |
| F4 | 权限表硬编码 | P1 | 业务角色（agent/customer）无处注册 | `register_role(role, permissions)` |
| F5 | 拿不到 database | P1 | 消费者要 session_factory，只能翻 `container` 私有字段 | `app.state.database` |
| F6 | 泛型模型名非法 | P1 | `Page[Item]` 作为 `$ref` 名字 → JSON Pointer 与 TS 标识符都不合法 | `schema_name()` 清洗为 `Page_Item_` |

修完后重新生成迁移：**4 张表**（`helpdesk.ticket/comment`、`platform.category/ticket_audit`），与项目实际模型完全一致。

## 3. 第二轮：G1–G6 已落地

| # | 摩擦 | 现在的写法 |
|---|---|---|
| G1 | 列表手写 dict | `return to_page(rows, total, limit=limit, offset=offset, schema=TicketOut)` |
| G2 | 每项目复制 tenant 解析 | `current_tenant_id()`（未开多租户自动回落默认租户） |
| G3 | 手写 EventEnvelope | `await emit(session, "ticket.created", {...}, tenant_id=tid)` |
| G4 | 消费者拿 session 别扭 | `Consumer(bus, session_factory, group=...).on("ticket.created")(handler)`，自带幂等去重 |
| G5 | 模块注册易漏 | `swiftapi new project <name>` 直接生成可运行项目（模板即 examples/helpdesk） |
| G6 | DTO 每个都写 `from_attributes=True` | `class TicketOut(OutModel)`，直接 `TicketOut.model_validate(ticket)` |

## 3.1 原始摩擦清单（保留记录）

| # | 摩擦 | 影响 | 建议 |
|---|---|---|---|
| G1 | 列表接口手写 `dict` 组装 | 每个模块重复 5 行样板 | 提供 `paginate()` 助手或 `Page[T]` 的文档化用法 |
| G2 | `tenant_of(request)` 每个项目复制一遍 | 容易写错（忘了 fallback 就会 400） | 内核提供 `current_tenant_id()` 依赖 |
| G3 | 事件信封手写 `EventEnvelope(...)` | 字段拼错只能运行时发现 | 提供 `Event` 基类 + 每个模块的类型化事件 |
| G4 | 消费者拿 DB 仍需 `app.state.database` | 不够"框架感" | `register_consumer(fn)` 支持注入 `Depends("uow")` |
| G5 | 模块注册全手动 | 新人容易漏 | 文档给一张"新增模块 checklist"（已有，需强化） |
| G6 | `TicketOut.model_validate(obj, from_attributes=True)` 重复 | 每个 DTO 一行样板 | 提供 `OutModel` 基类（`from_attributes=True` 预设） |

## 4. 结论

**可用**。一个熟悉 FastAPI 的工程师，照着示例能在半天内写出可运行的工单服务；框架把最容易写错的三件事（事务边界、租户隔离、错误格式）变成了"默认正确"。

但**不能宣称"开箱即用"**：F1/F2 属于"第一次使用就撞上"的问题——如果不修，别人 `pip install` 之后第一步就会怀疑这个框架坏了。修完之后，剩余摩擦都是样板代码级别，不影响正确性。

## 5. 复现

```bash
pytest tests/e2e -q                    # 端到端旅程
swiftapi db revision --models examples.helpdesk.models -m init --dir /tmp/m
uvicorn --factory examples.helpdesk.app:create_app --port 8000
```

---

## 6. 第三轮：clean-room 验证（独立开发者，8 分钟实测）

由一个**不了解本项目**的开发者，只读 README / examples/helpdesk/README，在 `/tmp/cleanroom` 复制品里从零跑。

**结论：照原文档 30 分钟内跑不通**——主推的第三条命令（helpdesk 迁移）在文档给出的 SQLite 配置下必然失败。

### 6.1 发现的问题与处理

| # | 问题 | 严重度 | 现象 | 状态 |
|---|---|---|---|---|
| A1 | SQLite 迁移 DDL 非法 | **P0** | `CREATE TABLE ... DEFAULT now()` → `near "(": syntax error`；SQLite 只认 `CURRENT_TIMESTAMP` | ✅ 已修：`DialectAdapter.current_timestamp_sql` |
| A2 | 迁移表名与运行期不一致 | **P0** | 迁移建 `helpdesk__ticket`，运行期查 `ticket` → `no such table` | ✅ 已修：命名空间不再参与物理命名（见 §15.1 变更） |
| A3 | 内核表未进迁移 | **P0** | `emit()` → `no such table: outbox` | ✅ 已修：`core/framework_models.py`，CLI 生成迁移时一并纳入 |
| B1 | 生成项目的启动目录错误 | P1 | `cd demo && uvicorn --factory demo.app` → `No module named 'demo'` | ✅ 已修：README 与 CLI 提示改为"从父目录启动" |
| B2 | JWT 没有任何文档 | P1 | 401 → 自签失败 → 缺 sub → 才通过，全靠猜 | ✅ 已修：模板 README 内置签发脚本 |
| B3 | 裸 `App()` 丢掉错误契约 | P1 | 未知路径/非法 UUID → **500**（应为 404/422） | ✅ 已修：`App.__init__` 默认注册错误处理器 |
| C1 | `swiftapi` 不在 PATH | P2 | Quickstart 缺 `source .venv/bin/activate` | ✅ 已修 |
| C2 | `make dev` 端口写死 | P2 | 无法覆盖，摘要里的端口是假的 | ✅ 已修：`PORT ?= 8000` |
| C3 | 空迁移目录假装成功 | P2 | `没有迁移文件` 且 exit 0 | ✅ 已改为显式提示 + 下一步命令 |
| C5 | 脚手架只改一半名字 | P2 | 生成项目仍是 `helpdesk` namespace / `Helpdesk API` 标题 | ✅ 已修 |
| C6 | 没有"加一个接口"的指引 | P1 | 文档只有框架级片段 | ⏳ 待补 `docs/guide/add-endpoint.md` |

### 6.2 修复后复测（同一路径）

```
swiftapi db revision --models examples.helpdesk.models → 7 张表
swiftapi db upgrade                                    → 22 条语句
sqlite 表：schema_migrations, ticket, comment, category,
          ticket_audit, outbox, processed_event, admin_audit
POST /api/v1/tickets → 201
POST /api/v1/tickets/{id}/close → 200
服务日志 Traceback 数量：0
```

**判断**：A1/A2/A3 都是"第一次使用就 100% 撞上"的问题，且 A2 的报错（`no such table`）与 DDL（`helpdesk__` 前缀）互相矛盾，新人只能读源码才能定位。修完之后，这条路径实测可走通。

### 6.3 教训

自己写的示例会不自觉地绕开坑：前两轮我验证时用的是 `metadata.create_all()`，**从来没走过 CLI 迁移**——所以 A1/A2/A3 三个 P0 在我的 e2e 里全部隐形。**必须让没写过这个框架的人来跑。**
