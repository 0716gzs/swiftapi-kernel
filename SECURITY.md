# 安全策略

## 支持版本

| 版本 | 状态 |
|---|---|
| 0.1.x | ✅ 接收安全报告 |

## 报告漏洞

**不要开公开 Issue。** 请使用 GitHub 的私密安全公告：

<https://github.com/0716gzs/swiftapi-kernel/security/advisories/new>

报告里请包含：影响版本、复现步骤/最小 PoC、影响面（数据泄漏/越权/RCE/DoS）、
以及你期望的修复时间。我们会在 **72 小时内确认**，**7 天内给出评估结论**。

## 安全边界（请先读）

框架的安全模型是**多租户（row / schema / database）+ 显式授权**，以下能力不在当前版本范围内：

- 物理隔离（`tenant.strategy=schema/database`）的租户 schema/库需先用
  `swiftapi db upgrade --tenant-schema <schema>` / `--database-url <url>` 建好；
  未初始化导致的连接失败、以及租户库本身的权限配置由部署方负责；
- 原生 SQL（`text()` / `exec_driver_sql()`）的自动租户过滤——调用方必须自己带 `tenant_id`；
- 网关配置错误（例如网关没有剥离客户端 `x-tenant-id` 却打开了
  `tenant.allow_trust_header_in_prod`）；
- 依赖数据库/宿主机权限才能利用的问题；
- 未实现能力（OTel、Mongo 后端、SQLite batch 迁移）的相关报告。

## 已有防护（自测，非第三方审计）

- JWT：算法白名单、`exp/sub` 必填、issuer/audience/clock skew；生产默认 RS256；
- 租户：JWT `tid` 优先、跨租户 404、查询层二次过滤、`TenantRequired` fail-closed；
- 管理后台：scrypt 口令、失败锁定 + IP 节流、CSRF 双提交 Cookie、审计哈希链、生产 IP 白名单；
- 上传：文件名净化、随机名、resolve 越界校验、大小/类型/part 数上限、扫描钩子；
- 出站：默认禁私网/链路本地/元数据地址，DNS 校验，白名单；
- 幂等：请求指纹 + 同 key 异体 409，记录与业务写入同事务；
- 配置：`SecretStr`、启动摘要只输出指纹、生产非法组合拒绝启动。

> 这是一份**自测清单**，不是第三方渗透测试结论。1.0 之前建议做一次独立审计；
> 委托范围与必测项见本地 `docs/security/external-audit-scope.md`（不随公开仓库分发）。

## 独立审计状态

- 当前版本：**未完成第三方独立审计**（本文与本地 `docs/security/audit-2026-12-01.md` 均为自审，
  后者不随仓库分发）；
- 已完成：`bandit -ll`、`pip-audit`、跨方言迁移测试、多租户隔离测试、干净安装冒烟；
- 发布建议：0.1.x 可作为 Beta 发布；1.0 前完成外部审计并公开摘要。

## 依赖与供应链

```bash
make audit     # bandit（静态）+ pip-audit（已知 CVE）
```

CI 的 `security` job 会在每次 PR 执行同样的检查；发布前必须绿。
