#!/usr/bin/env bash
# 生产启动示例：worker 数按 CPU 核数给
set -euo pipefail
exec uvicorn --factory __PROJECT__.app:create_app \
  --host 0.0.0.0 --port "${PORT:-8001}" --workers "${WORKERS:-4}"
