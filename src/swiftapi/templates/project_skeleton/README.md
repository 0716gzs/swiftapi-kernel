# __PROJECT__

由 `swift-api startproject __PROJECT__` 生成。

```bash
# 建表（先给 app 加模型）
swift-api db revision --models __PROJECT__.apps.<app>.model -m init --dir migrations
swift-api db upgrade --dir migrations

# 启动
python start.py --reload
# 或
uvicorn --factory __PROJECT__.app:create_app --port 8001
```

- 文档 <http://127.0.0.1:8001/docs>
- 后台 <http://127.0.0.1:8001/admin>

首个后台账号（Web 不开放注册）：

```bash
swiftapi admin create-user -u admin -p '换成强口令' -s __PROJECT__.conf.settings
```
- 新增应用：`swift-api startapp <name>`（默认建在 `apps/` 下）
