# 发布流程

PyPI 发行名：`swiftapi-kernel`（import 包名与 CLI 命令仍是 `swiftapi`）。
**发布全自动化**：改完代码 → 改版本号 → push 到 `main`，
GitHub Actions 自动判定、打包、上传 PyPI、打 tag、建 Release。

## 0. 一句话流程

```bash
# 1) 改代码
git add -A && git commit -m "feat: xxx"

# 2) 只改这一处版本号（0.1.0 → 0.1.1）
#    make bump V=0.1.1      # 等价于手改 src/swiftapi/version.py 的 __version__

# 3) push 到 main —— 剩下全自动
git push origin main
```

`.github/workflows/publish.yml` 会在 push 到 `main` 且 `src/swiftapi/version.py` 变化时启动：

1. **detect version**：从 `version.py` 读版本号；若 PyPI 上已存在该版本，或版本号与上一提交相同 → 跳过（不会报红）；
2. **quality gate**：`ruff` + `tests/unit` 全绿才继续；
3. **build**：`uv build` + `twine check`，并校验 wheel 版本号与 `__version__` 一致；
4. **publish**：用仓库 Secret `PYPI_API_TOKEN` 上传到 PyPI（`skip-existing` 兜底）；
5. **tag & release**：打 `vX.Y.Z` tag，附 wheel/sdist 建 GitHub Release。

## 1. 版本号：单一来源

版本号**只有一处**：`src/swiftapi/version.py`。推荐用命令改，避免手滑：

```bash
make bump V=0.1.1
```

```python
__version__ = "0.1.1"
```

`pyproject.toml` 用 `dynamic = ["version"]` + `[tool.hatch.version]` 从它读取，
因此打包版本、`swiftapi version`、`/version`、Prometheus 指标**永远一致**，不会出现两处不同步。

另外记得在 `CHANGELOG.md` 增加对应小节（给人看，不参与构建）。

### 1.1 依赖清单（requirements.txt）

`requirements.txt` / `requirements-dev.txt` 不是手写的，由 `uv.lock` 导出：

```bash
make req     # = uv export --no-hashes ... -o requirements.txt / requirements-dev.txt
```

改了 `pyproject.toml` 的依赖后重跑一次并提交，保证本地、CI、PyPI 三处解析一致。
`uv.lock` 本身也要提交，CI 的 `uv sync` 直接用它，构建可复现。

## 2. 一次性配置（GitHub Secrets）

token 存放在本地 `.account.txt`（已被 `.gitignore` 忽略，不会进仓库）：

```bash
gh secret set PYPI_API_TOKEN --repo 0716gzs/swiftapi-kernel \
  --body "$(sed -n 's/^token = //p' .account.txt)"
```

等价的手动路径：仓库 **Settings → Secrets and variables → Actions → New repository secret**，
名字 `PYPI_API_TOKEN`，值填 token。

> workflow 里用了 `environment: pypi`。GitHub 会在首次运行时自动创建该环境；
> 若想加人工审批，在 **Settings → Environments → pypi** 配置 required reviewers。

## 3. 发布前门禁（可选，本地先跑）

```bash
make check      # ruff + mypy + import-linter + 全量测试（含 services/mall）
make cov        # 覆盖率 ≥ 85%
uv build && uvx twine check dist/*
```

CI 的 `ci.yml` 在每个 push/PR 上已经跑全矩阵（Ubuntu/macOS/Windows × 3.12、PG/MySQL/Redis/RabbitMQ），
`publish.yml` 里的 gate 只是**发布前的最后一道**（ruff + 单元测试），避免带病发包。

## 4. 手动触发 / 重跑

GitHub → Actions → **publish** → *Run workflow*：

- 默认：仍会做「版本号是否已发布」校验；
- 勾选 `force`：忽略「版本号未变化」判断，强制尝试发布（**同版本 PyPI 仍会拒绝**，这是 PyPI 侧规则，无法绕过）。

本地兜底上传（CI 故障时）：

```bash
uv build
TWINE_USERNAME=__token__ \
TWINE_PASSWORD="$(sed -n 's/^token = //p' .account.txt)" \
  uvx twine upload dist/*
```

### 4.1 上传报 403 的排查（首次发布最容易踩）

```
403 The user '0716gzs' isn't allowed to upload to project 'swiftapi'.
```

认证本身是**成功**的（否则报 `Invalid or non-existent authentication information`），
所以问题只可能在这两处：

| 原因 | 判定方法 | 处理 |
|---|---|---|
| **名字不可用**：`swiftapi` 已被他人注册但从未发版（JSON API 查不到，因为没有任何 release） | <https://pypi.org/manage/projects/> 里看不到 `swiftapi`，但你上传被拒 | 换一个 PyPI 上确实没人占用的发行名（**保留** `import swiftapi` 与 `swiftapi` 命令不动，只改 `pyproject.toml` 的 `name`），或按 PEP 541 申请转移 |
| **token 被限定到某个项目** | <https://pypi.org/manage/account/token/> 看该 token 的 Scope | 新建 scope 为 **Entire account (all projects)** 的 token，更新 `.account.txt` 与仓库 Secret |

判断技巧：项目级 token 无法**创建**新项目，所以首次发布必须用整账号级 token，
或改用下面的 Trusted Publishing（pending publisher 允许给“还不存在的项目”预授权）。

## 5. 发布后验证

```bash
python -m venv /tmp/verify
/tmp/verify/bin/pip install "swiftapi-kernel==0.1.0"
/tmp/verify/bin/swiftapi version

cd /tmp && /tmp/verify/bin/swiftapi new project demo --path .
cd demo && /tmp/verify/bin/swiftapi check
/tmp/verify/bin/swiftapi db revision --models demo.models -m init --dir migrations
/tmp/verify/bin/swiftapi db upgrade --dir migrations
/tmp/verify/bin/swiftapi run --port 8099   # 另开终端 curl localhost:8099/livez
```

## 6. 回滚

- 发现严重问题时，在 PyPI 执行 **Yank**（不要删版本）；
- 在 `CHANGELOG.md` 标记 `yanked` 原因；
- 发修复版本时递增 patch 号，**不复用**已上传过的版本号（PyPI 永久保留）。

## 7. 版本策略

- `0.1.x`：Beta，允许不兼容变更，但必须在 CHANGELOG 标注 `BREAKING`；
- `1.0`：稳定公共 API，语义化版本；
- 安全修复优先发 patch，不夹带行为变更。
