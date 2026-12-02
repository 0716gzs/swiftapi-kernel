"""admin 应用：用户 / 登录 / 验证码 —— 五层结构的参考实现。

目录约定（每个 app 都一样）：

    api/     HTTP 适配，零业务逻辑
    schema/  请求 / 响应契约
    service/ 用例、事务边界
    crud/    数据访问，只拼查询
    model/   表结构
"""
