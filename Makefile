SHELL := /bin/sh
PYTHON ?= python3.12
VENV := .venv

.DEFAULT_GOAL := help

.PHONY: help guard-node guard-python guard-docker bootstrap check test e2e demo demo-stack down logs migrate

help:
	@echo "Group Brain development commands"
	@echo "  make bootstrap  Install Node and Python development dependencies"
	@echo "  make check      Run TypeScript, Python lint, format, and type checks"
	@echo "  make test       Run workspace and backend unit tests"
	@echo "  make e2e        Run the deterministic MVP release-gate tests"
	@echo "  make demo       Run the fixed no-network MVP demo scenario"
	@echo "  make demo-stack Build and start the local Compose demo stack"

guard-node:
	@command -v node >/dev/null 2>&1 || { echo >&2 "Node.js 22+ is required."; exit 2; }
	@command -v npm >/dev/null 2>&1 || { echo >&2 "npm 10+ is required."; exit 2; }
	@node -e 'const major=Number(process.versions.node.split(".")[0]); if (major < 22) process.exit(1)' || { echo >&2 "Node.js 22+ is required."; exit 2; }

guard-python:
	@command -v $(PYTHON) >/dev/null 2>&1 || { echo >&2 "Python 3.12+ is required (set PYTHON=/path/to/python if needed)."; exit 2; }
	@$(PYTHON) -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)' || { echo >&2 "Python 3.12+ is required."; exit 2; }

guard-docker:
	@command -v docker >/dev/null 2>&1 || { echo >&2 "Docker with Compose v2 is required."; exit 2; }
	@docker compose version >/dev/null 2>&1 || { echo >&2 "Docker Compose v2 is required."; exit 2; }

bootstrap: guard-node guard-python
	npm install --package-lock=false
	$(PYTHON) -m venv $(VENV)
	$(VENV)/bin/python -m pip install --upgrade pip
	$(VENV)/bin/python -m pip install -e './backend[dev]'

check: guard-node guard-python
	@test -d node_modules || { echo >&2 "Node dependencies are missing; run make bootstrap."; exit 2; }
	@test -x $(VENV)/bin/ruff || { echo >&2 "Python dependencies are missing; run make bootstrap."; exit 2; }
	npm run check
	$(VENV)/bin/ruff format --check backend
	$(VENV)/bin/ruff check backend
	cd backend && ../$(VENV)/bin/mypy app

test: guard-node guard-python
	@test -d node_modules || { echo >&2 "Node dependencies are missing; run make bootstrap."; exit 2; }
	@test -x $(VENV)/bin/pytest || { echo >&2 "Python dependencies are missing; run make bootstrap."; exit 2; }
	npm run test
	cd backend && ../$(VENV)/bin/pytest

e2e: guard-python
	@test -x $(VENV)/bin/pytest || { echo >&2 "Python dependencies are missing; run make bootstrap."; exit 2; }
	cd backend && $(abspath $(VENV))/bin/pytest tests/e2e

demo: guard-python
	PYTHON=$(abspath $(VENV))/bin/python ./scripts/demo-e2e.sh

demo-stack: guard-docker
	docker compose --env-file .env.example up --build

down: guard-docker
	docker compose --env-file .env.example down

logs: guard-docker
	docker compose --env-file .env.example logs --follow

migrate: guard-docker
	docker compose --env-file .env.example run --rm api alembic upgrade head
