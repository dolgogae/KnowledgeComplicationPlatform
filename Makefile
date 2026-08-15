SHELL := /bin/sh
PYTHON ?= python3.12
VENV := .venv
RELEASE_ENV ?= .env.production

.DEFAULT_GOAL := help

.PHONY: help guard-node guard-python guard-docker bootstrap check test e2e demo demo-stack down logs migrate release-config release release-down release-logs backup restore restore-apply

help:
	@echo "Group Brain development commands"
	@echo "  make bootstrap  Install Node and Python development dependencies"
	@echo "  make check      Run TypeScript, Python lint, format, and type checks"
	@echo "  make test       Run workspace and backend unit tests"
	@echo "  make e2e        Run the deterministic MVP release-gate tests"
	@echo "  make demo       Run the fixed no-network MVP demo scenario"
	@echo "  make demo-stack Build and start the local Compose demo stack"
	@echo "  make release    Validate and start the HTTPS production stack"
	@echo "  make backup BACKUP_DIR=/absolute/new/path"
	@echo "  make restore BACKUP_DIR=/absolute/path  Validate and dry-run restore"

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
	npm ci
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

release-config: guard-docker
	@test -f "$(RELEASE_ENV)" || { echo >&2 "Missing $(RELEASE_ENV); see docs/operations-runbook.md."; exit 2; }
	docker compose --env-file "$(RELEASE_ENV)" -f docker-compose.prod.yml config --quiet

release: release-config
	docker compose --env-file "$(RELEASE_ENV)" -f docker-compose.prod.yml up -d --build --wait

release-down: guard-docker
	docker compose --env-file "$(RELEASE_ENV)" -f docker-compose.prod.yml down

release-logs: guard-docker
	docker compose --env-file "$(RELEASE_ENV)" -f docker-compose.prod.yml logs --follow

backup: guard-docker
	@test -n "$(BACKUP_DIR)" || { echo >&2 "Set BACKUP_DIR to a new absolute directory."; exit 2; }
	KCP_RELEASE_ENV_FILE="$(abspath $(RELEASE_ENV))" ./scripts/backup-release.sh --output-dir "$(BACKUP_DIR)"

restore:
	@test -n "$(BACKUP_DIR)" || { echo >&2 "Set BACKUP_DIR to an absolute backup directory."; exit 2; }
	KCP_RELEASE_ENV_FILE="$(abspath $(RELEASE_ENV))" ./scripts/restore-release.sh --backup-dir "$(BACKUP_DIR)"

restore-apply: guard-docker
	@test -n "$(BACKUP_DIR)" || { echo >&2 "Set BACKUP_DIR to an absolute backup directory."; exit 2; }
	@test "$(CONFIRM)" = "REPLACE_GROUP_BRAIN_DATA" || { echo >&2 "Set CONFIRM=REPLACE_GROUP_BRAIN_DATA."; exit 2; }
	KCP_RELEASE_ENV_FILE="$(abspath $(RELEASE_ENV))" ./scripts/restore-release.sh --backup-dir "$(BACKUP_DIR)" --apply --confirm "$(CONFIRM)"
