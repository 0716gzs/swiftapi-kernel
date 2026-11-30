# __APP__

由 `swift-api startapp __APP__` 生成，已自动挂载到 `/api/v1/__APP__`。

| 目录 | 职责 | 禁止 |
|---|---|---|
| `api/` | HTTP 适配、参数绑定 | 业务分支、数据库访问 |
| `schema/` | 请求/响应契约 | import model |
| `service/` | 用例、事务边界、事件 | import fastapi、拼 SQL |
| `crud/` | 数据访问 | 业务规则、commit |
| `model/` | 表结构 | 业务方法 |

验证：

```bash
curl localhost:8001/api/v1/__APP__/ping
```
