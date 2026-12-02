# __APP__

由 `swiftapi startapp __APP__` 生成，已自动挂载到 `/api/v1/__APP__`，并自带一条能跑的
CRUD 竖切（`__ENTITY__`）。

| 目录 | 职责 | 禁止 |
|---|---|---|
| `api/` | HTTP 适配、参数绑定 | 业务分支、数据库访问 |
| `schema/` | 请求/响应契约 | import model |
| `service/` | 用例、事务边界、事件 | import fastapi、拼 SQL |
| `crud/` | 数据访问 | 业务规则、commit |
| `model/` | 表结构 | 业务方法 |

默认接口：

```
POST   /api/v1/__APP__/__ENTITY__       创建
GET    /api/v1/__APP__/__ENTITY__       列表（分页）
GET    /api/v1/__APP__/__ENTITY__/{id}  详情
PATCH  /api/v1/__APP__/__ENTITY__/{id}  更新
DELETE /api/v1/__APP__/__ENTITY__/{id}  删除
GET    /api/v1/__APP__/ping             存活检查
```

验证：

```bash
curl -X POST localhost:8001/api/v1/__APP__/__ENTITY__ \
  -H 'Content-Type: application/json' -d '{"name": "demo"}'
curl localhost:8001/api/v1/__APP__/__ENTITY__
```

模型已登记到项目 `models.py`，直接跑迁移即可建表：

```bash
swiftapi db revision --models <project>.models -m "add __ENTITY__" --dir migrations
swiftapi db upgrade --dir migrations
```
