# __PROJECT__

由 `swiftapi new project __PROJECT__ --path .` 生成。

## 目录

```
__PROJECT__/
├── main.py                  # 应用入口：装配 + 本地启动
├── models.py                # 迁移入口（导入各 app 的模型）
├── core/settings.py         # 配置（唯一改动点）
├── database/db.py           # 事务依赖 `Uow`
├── common/                  # 跨 app 复用的契约/工具
├── middleware/              # 项目级 ASGI 中间件
├── utils/                   # 无状态工具
├── log/                     # 运行日志目录
├── tests/                   # 项目测试
└── apps/
    ├── router.py            # 项目级路由：/api/v1 + 按 app 名挂载
    └── admin/               # 示例应用：用户 / 登录 / 验证码
        ├── router.py
        ├── api/             # HTTP 适配
        ├── schema/          # 契约
        ├── service/         # 用例 + 事务边界
        ├── crud/            # 数据访问
        └── model/           # 表结构
```

## 起步

```bash
# 1) 建表
swiftapi db revision --models __PROJECT__.models -m init --dir migrations
swiftapi db upgrade --dir migrations

# 2) 启动（自动发现项目应用）
python main.py --reload
# 或：swiftapi run --port 8001
```

- 文档 <http://127.0.0.1:8001/docs>
- 后台 <http://127.0.0.1:8001/admin>

## 示例接口（apps/admin）

```bash
# 初始化管理员（仅首次；之后创建用户需要 users:write 权限）
curl -X POST localhost:8001/api/v1/admin/auth/register \
  -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"admin12345"}'

# 登录拿 JWT
TOKEN=$(curl -s -X POST localhost:8001/api/v1/admin/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"admin12345"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["access_token"])')

# 用户列表
curl localhost:8001/api/v1/admin/users -H "Authorization: Bearer $TOKEN"

# 验证码（登录时可带上 captcha_id / captcha_code）
curl localhost:8001/api/v1/admin/captcha
```

## 新增应用

```bash
swiftapi startapp orders      # 生成到 apps/orders，自动挂到 /api/v1/orders
```

新表记得在 `models.py` 里 import，否则迁移扫不到。
