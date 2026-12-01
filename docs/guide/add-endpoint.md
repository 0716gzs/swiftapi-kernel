# 在已有项目里加一个接口

三种方式，按推荐顺序。

## 方式一：CLI 生成（推荐）

```bash
swiftapi new endpoint assign_ticket \
  --project demo \
  --path . \
  --method POST \
  --route "/tickets/{ticket_id}/assign" \
  --prefix "/tickets" \
  --permission "demo:write"
```

生成 `demo/endpoints/assign_ticket.py`，**一个文件自包含**：

```python
router = Router(prefix="/tickets", tags=("assign",))

class AssignTicketRequest(StrictModel):
    example: str = Field(min_length=1, max_length=64)

class AssignTicketResponse(StrictModel):
    ok: bool

@router.post("/tickets/{ticket_id}/assign", response_model=AssignTicketResponse)
async def assign_ticket(
    payload: AssignTicketRequest,
    uow: Annotated[UnitOfWork, Depends("uow")],
    principal: Annotated[Principal, Depends(require_permission("demo:write"))],
) -> AssignTicketResponse:
    raise FeatureNotImplemented("assign_ticket 尚未实现")
```

`--route` 写**完整路径**，`--prefix` 只设 Router 前缀；两者都写全时 CLI 会自动去重（不会生成 `/orders/orders/{id}/refund`）。
不传 `--prefix` 时，自动取路径第一段作为前缀。

**不需要改 `app.py`**：`endpoints/__init__.py` 的 `load_routers()` 会在启动时扫描项目目录并装配。

生成后立刻可用（返回 501）：

```bash
uvicorn --factory demo.app:create_app --port 8000
curl -X POST localhost:8000/tickets/xxx/assign -H "Authorization: Bearer $TOKEN" \
  -d '{"example":"x"}' -H 'content-type: application/json'
# -> 501 NOT_IMPLEMENTED（不是假装 200）
```

### Django 风格项目：生成到应用内

`startproject` 生成的项目用三级路由（项目 → app → api），此时加 `--app`：

```bash
swiftapi new endpoint daily_sales \
  --project mall --app sales \
  --method GET --route "/reports/daily" --permission sales:manage
```

生成 `mall/apps/sales/api/daily_sales.py`，路由**相对于** `/api/v1/sales`，
`apps/sales/api/__init__.py` 会自动扫描装配，同样不需要改任何既有文件。
`--app-dir` 可指定自定义应用目录（默认 `apps`）。

## 方式一之外：直接要一套 CRUD

```bash
swiftapi new resource order --project demo
```

生成 `demo/resources/order/` 六个文件：`model / schemas / service / router / test_api / __init__`，
**自带 2 个能跑通的测试**（CRUD 往返 + 跨租户 404）：

```bash
pytest demo/resources/order/test_api.py -q     # 2 passed
```

生成物是"可用的最小业务"，不是 TODO 骨架：

| 文件 | 内容 |
|---|---|
| `model.py` | `TenantScopedModel` + 时间戳/软删/乐观锁 |
| `schemas.py` | Create / Update / Out（`OutModel`） |
| `service.py` | 5 个用例，UoW 事务 + `emit()` 事件 |
| `router.py` | POST/GET/GET one/PATCH/DELETE，`Page[T]` 分页 |
| `test_api.py` | 起临时库 + 签 JWT + 打接口，断言 201/200/204/404 |

需要加字段：改 `model.py` 和 `schemas.py`，再 `swiftapi db revision`。
需要换实体名/前缀：`--prefix shipments`。

### 幂等（默认开启）

生成的 POST 支持 `Idempotency-Key`：

```bash
curl -X POST localhost:8000/api/v1/orders -H "Idempotency-Key: k-1" -d '{"name":"x"}'
# 第二次同 key 同体 → 201 + Idempotent-Replayed: true（返回首次响应）
# 同 key 不同体 → 409 IDEMPOTENCY_KEY_REUSED
```

实现要点：幂等记录与业务写入**同一个事务**（`create_in_session`），不会出现"业务成功但没记住 key"。
不需要时：`swiftapi new resource order --no-idempotency`。

## 方式二：手工加文件（同样的约定）

在 `demo/endpoints/` 下新建 `.py`，定义模块级 `router = Router(...)` 即可。
只要满足"模块里有 `router` 且是 `Router` 实例"，就会被 `load_routers()` 收集。

## 方式三：加到既有模块的路由里

已有 `demo/api.py` 的项目（例如 helpdesk 模板），直接在该 Router 上加：

```python
@router.post("/{ticket_id}/assign", response_model=AssignOut)
async def assign(ticket_id: UUID, payload: AssignIn, uow: Annotated[UnitOfWork, Depends("uow")], ...):
    ...
```

## 实现清单（把 501 变成 200）

| 步骤 | 做什么 |
|---|---|
| 1 | 改 `Request/Response` 模型字段（`StrictModel`，`extra="forbid"`） |
| 2 | 业务写进 `service.py`（不要在 handler 里写 SQL） |
| 3 | 需要新表 → 在 `models.py` 加 `TenantScopedModel`，然后 `swiftapi db revision --models demo.models` |
| 4 | 需要发事件 → `await emit(uow.session, "demo.xxx", {...}, tenant_id=tid)` |
| 5 | 补权限：`register_role("agent", frozenset({"demo:write"}))` |
| 6 | 加测试：正常路径 + 权限 403 + 跨租户 404 |

## 常见卡点

| 现象 | 原因 |
|---|---|
| 路由 404 | 文件不在 `endpoints/` 下，或模块里没有 `router` |
| 403 PERMISSION_DENIED | 角色没有该权限（`register_role` 里补） |
| 400 TENANT_REQUIRED | 请求没带租户（JWT 的 `tid` 或 `X-Tenant-Id`） |
| 500 `no such table` | 忘了生成/执行迁移 |
| 改了代码没生效 | `--reload` 没开，或没重启 uvicorn |
