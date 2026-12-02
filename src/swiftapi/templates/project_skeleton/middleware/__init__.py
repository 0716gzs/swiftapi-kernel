"""项目级中间件：只放纯 ASGI 中间件。

内核已提供日志 / 限流 / 租户 / 认证等，这里只补项目特有的横切逻辑。
装配方式见 `access_log.py` 顶部注释（在 create_app 里 add_middleware）。
"""
