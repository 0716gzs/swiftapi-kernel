PY ?= .venv/bin/python
PORT ?= 8000
SWIFTAPI ?= $(PY) -m swiftapi.cli.main

.PHONY: help install dev run test cov lint fmt type check arch audit test-matrix test-services bench clean req

help:
	@echo "make install  安装依赖（含 dev）"
	@echo "make dev      开发模式启动（自动重载）"
	@echo "make run      生产模式启动"
	@echo "make test     单元 + 集成测试"
	@echo "make cov      覆盖率"
	@echo "make lint     ruff 检查"
	@echo "make fmt      ruff 格式化"
	@echo "make type     mypy 严格模式"
	@echo "make arch     分层依赖检查（import-linter）"
	@echo "make audit    安全审计（bandit + pip-audit）"
	@echo "make check    lint + type + arch + test 全量门禁"
	@echo "make req      从 uv.lock 重新导出 requirements.txt / requirements-dev.txt"
	@echo "make bench    k6 压测（需安装 k6）"

install:
	uv pip install -e ".[dev]"

dev:
	$(PY) -m uvicorn --factory swiftapi.app.factory:create_app --reload --port $(PORT)

run:
	$(PY) -m uvicorn --factory swiftapi.app.factory:create_app --host 0.0.0.0 --port $(PORT) --workers 1

test:
	$(PY) -m pytest

cov:
	$(PY) -m pytest --cov --cov-report=term-missing

lint:
	$(PY) -m ruff check src tests services

fmt:
	$(PY) -m ruff format src tests services
	$(PY) -m ruff check --fix src tests services

type:
	$(PY) -m mypy

arch:
	.venv/bin/lint-imports

# 依赖清单：版本号来自 uv.lock，改 pyproject.toml 后重跑本目标并提交
req:
	uv export --no-hashes --no-dev --no-emit-project -o requirements.txt
	uv export --no-hashes --extra dev --no-emit-project -o requirements-dev.txt

audit:
	$(PY) -m bandit -q -ll -r src
	$(PY) -m pip_audit --skip-editable --cache-dir .audit-cache

check: lint type arch test

# 需要本地起依赖：pg/mysql/redis/rabbitmq
test-services:
	SWIFTAPI_TEST_REDIS_URL=$${REDIS_URL:-redis://127.0.0.1:6379/0} \
	SWIFTAPI_TEST_RABBITMQ_URL=$${RABBITMQ_URL:-amqp://guest:guest@127.0.0.1:5672/} \
	$(PY) -m pytest tests/integration -q

test-matrix:
	@echo "== SQLite"; $(PY) -m pytest tests/integration -q
	@echo "== PostgreSQL"; SWIFTAPI_TEST_DATABASE_URL=$(PG_URL) $(PY) -m pytest tests/integration -q
	@echo "== MySQL"; SWIFTAPI_TEST_DATABASE_URL=$(MY_URL) $(PY) -m pytest tests/integration -q

bench:
	BASE_URL=$(BASE_URL) RPS=$(RPS) TOKEN=$(TOKEN) k6 run tests/perf/load.js

clean:
	rm -rf .pytest_cache .mypy_cache .ruff_cache htmlcov .coverage coverage.xml
	find . -name "__pycache__" -type d -prune -exec rm -rf {} +
