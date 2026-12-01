#!/usr/bin/env bash
# 生产启动示例：worker 数按 CPU 核数给（SQLite 单写者，默认 1）
set -euo pipefail

# 固定工作目录到项目根：配置里的相对路径（sqlite 文件、logs/）才稳定。
# 项目包在上一级目录，用 --app-dir 让 `__PROJECT__` 可导入。
PROJECT_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT_ROOT"

# 用 `python -m uvicorn` 而不是裸 `uvicorn`：没激活 venv 时也能用 PYTHON 指定解释器
exec "${PYTHON:-python}" -m uvicorn --factory __PROJECT__.app:create_app \
  --app-dir "$PROJECT_ROOT/.." \
  --host 0.0.0.0 --port "${PORT:-8001}" --workers "${WORKERS:-1}"
