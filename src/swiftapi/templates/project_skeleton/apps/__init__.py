"""业务应用集合：每个子包 = 一个 app（api / crud / model / schema / service）。

- `apps/router.py`：项目级路由，自动扫描本包下每个 app 的 `router.py`；
- `apps/<name>/`：单个应用，五层结构，由 `swiftapi startapp <name>` 生成。
"""
