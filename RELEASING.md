# 发布流程

PyPI 包名：`swiftapi`。发布只能通过 GitHub Actions 的 **Trusted Publishing**（OIDC），
不保存长期 PyPI Token。

## 1. 版本号

三处必须一致：

- `pyproject.toml` 的 `version`
- `src/swiftapi/version.py` 的 `__version__`
- `CHANGELOG.md` 增加对应小节

```bash
grep -n "version" pyproject.toml | head -2
grep -n "__version__" src/swiftapi/version.py
```

## 2. 发布前门禁

```bash
make check      # ruff + mypy + import-linter + 全量测试（含 services/mall）
make audit      # bandit + pip-audit
make cov        # 覆盖率 ≥ 85%
```

本地构建与元数据校验：

```bash
uv build
twine check dist/*
```

产物必须是：

- wheel ≈ 259 KB，包含 `py.typed`、`templates/`、`LICENSE`；
- sdist ≈ 300 KB，含 `src/ tests/ examples/ services/mall` 与根目录文档；
- 不含 `.venv`、`.db`、日志、缓存。

## 3. PyPI Trusted Publisher 配置（首次）

在 <https://pypi.org/manage/account/publishing/> 添加：

| 字段 | 值 |
|---|---|
| PyPI Project Name | `swiftapi` |
| Owner | `0716gzs` |
| Repository name | `SwiftAPI` |
| Workflow name | `release.yml` |
| Environment name | `pypi` |

同时在 GitHub 仓库 Settings → Environments 创建 `pypi` 环境（可加 required reviewers）。

## 4. 发版

```bash
git tag -a v0.1.0 -m "swiftapi 0.1.0"
git push origin v0.1.0
```

`release.yml` 会：

1. `uv build` + `twine check`；
2. 生成 `SHA256SUMS` 并上传 artifact；
3. 通过 OIDC 发布到 PyPI（`pypa/gh-action-pypi-publish`）；
4. 在 GitHub Release 附上 wheel/sdist 与校验和。

## 5. 发布后验证

```bash
python -m venv /tmp/verify && /tmp/verify/bin/pip install "swiftapi==0.1.0"
/tmp/verify/bin/swiftapi version
cd /tmp && /tmp/verify/bin/swiftapi new project demo --path .
cd demo && /tmp/verify/bin/swiftapi check && /tmp/verify/bin/swiftapi db upgrade --dir migrations
```

## 6. 回滚

- 发现严重问题时，在 PyPI 执行 **Yank**（不要删版本）；
- 在 CHANGELOG 标记 `yanked` 原因；
- 发修复版本时递增 patch 号，不复用已上传的版本号。

## 7. 版本策略

- `0.1.x`：Beta，允许不兼容变更，但必须在 CHANGELOG 标注 `BREAKING`；
- `1.0`：稳定公共 API，语义化版本；
- 安全修复优先发 patch，不夹带行为变更。
