# Helpdesk 示例：用 SwiftAPI 写一个真实服务

```bash
# 1) 建表（迁移）
swiftapi db revision --models examples.helpdesk.models -m "init helpdesk" --dir migrations
SWIFTAPI__DATABASE__URL=sqlite+aiosqlite:///./helpdesk.db swiftapi db upgrade --dir migrations

# 2) 启动
uvicorn --factory examples.helpdesk.app:create_app --port 8000

# 3) 建后台账号（Web 不开放注册）
swiftapi admin create-user -u admin -p 'admin12345' -s examples.helpdesk.settings

# 4) 看文档 / 后台
open http://127.0.0.1:8000/docs
open http://127.0.0.1:8000/admin
```

包含的能力：租户表（ticket/comment）+ 平台表（category/audit）、五层结构、事件 Outbox → 消费 → 审计、管理后台、文档页、JWT 租户 claim。

代码量：8 个文件 / 约 420 行（含注释）。
