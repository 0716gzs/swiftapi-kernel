# __PROJECT__

由 `swift-api startproject __PROJECT__` 生成。

```bash
# 建表（先在 apps/<app>/model/ 加模型，并在 __PROJECT__/models.py 里 import）
swift-api db revision --models __PROJECT__.models -m init --dir migrations
swift-api db upgrade --dir migrations

# 启动（自动发现项目应用）
swiftapi run --port 8001
# 或
python start.py --reload
```

- 文档 <http://127.0.0.1:8001/docs>
- 后台 <http://127.0.0.1:8001/admin>

首个后台账号（Web 不开放注册）：

```bash
swiftapi admin create-user -u admin -p '换成强口令'
# 在项目根目录可省略 -s（自动发现 conf/settings.py）
```
- 新增应用：`swift-api startapp <name>`（默认建在 `apps/` 下）
