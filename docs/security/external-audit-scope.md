# 外部安全审计范围（交付给第三方）

> 本文件是**审计委托范围**，不是审计结论。代码内的自审见
> [audit-2026-12-01.md](audit-2026-12-01.md)。

## 目标

验证 0.1.x 在“行级 / schema 级 / database 级租户”三种部署下的隔离、认证、
上传、出站与后台安全；产出可复现的漏洞清单与修复验证。

## 资产与入口

| 资产 | 说明 |
|---|---|
| HTTP API | `/api/v1/**`，JWT Bearer；OpenAPI `/openapi.json` |
| 管理后台 | `/admin`，Cookie 会话 + CSRF + IP 白名单 |
| 上传 | multipart / 流式，落盘前净化/扫描钩子 |
| 出站 | `OutboundClient`（SSRF 防护、白名单） |
| 数据层 | SQLite / PostgreSQL / MySQL；迁移引擎 |
| 租户路由 | row / schema（PG）/ database（PG/MySQL/SQLite 文件） |

## 必测项

1. **租户越权**：伪造 `tid`、`x-tenant-id`、跨 schema/跨库 ID 猜测；确认 404/403；
2. **JWT**：算法混淆、`kid`、过期、issuer/audience、超大 token；
3. **后台**：CSRF、登录暴力/锁定绕过、Cookie 固定、越权模型操作；
4. **上传**：路径穿越、双扩展名、Content-Type 欺骗、zip bomb、扫描超时；
5. **SSRF**：私网/链路本地/元数据/DNS rebinding/重定向；
6. **SQL**：迁移说明注入、排序白名单、原生 SQL 租户过滤；
7. **多租户物理隔离**：schema `search_path`、独立库路由、平台表/中继边界；
8. **供应链**：wheel/sdist 内容、依赖 CVE、构建可复现性；
9. **DoS**：请求体、part 数、连接池、限流、超时预算。

## 环境

```bash
uv sync --extra dev
uv run pytest -q                 # 自测基线
uv run bandit -q -ll -r src
uv run pip-audit --skip-editable
```

提供两套环境：SQLite（功能）与 PostgreSQL（schema/物理隔离 + 压测）。
测试租户：`acme` / `beta`；管理员账号由 `swiftapi admin create-user` 创建。

## 交付物

- 按 CVSS 分级的问题清单（复现步骤、影响、修复建议）；
- 对每个 High/Critical 的修复复测结论；
- 一页管理层摘要（是否可发布 1.0）。

## 联系

见 [SECURITY.md](../../SECURITY.md)；不要在公开 Issue 中贴漏洞细节。
