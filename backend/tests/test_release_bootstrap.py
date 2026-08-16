from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from alembic.script import ScriptDirectory

from app.db import readiness
from app.db.readiness import check_database_readiness, expected_migration_heads

REPOSITORY_ROOT = Path(__file__).parents[2]
MIGRATIONS = REPOSITORY_ROOT / "backend" / "migrations"


def _compose(name: str) -> dict[str, Any]:
    return yaml.safe_load((REPOSITORY_ROOT / name).read_text(encoding="utf-8"))


def test_alembic_history_is_a_single_complete_revision_chain() -> None:
    scripts = ScriptDirectory(str(MIGRATIONS))
    revisions = list(scripts.walk_revisions())
    revision_ids = {revision.revision for revision in revisions}
    migration_files = list((MIGRATIONS / "versions").glob("[0-9]*.py"))

    assert expected_migration_heads(MIGRATIONS) == frozenset({scripts.get_current_head()})
    assert len(revisions) == len(migration_files)
    assert len(revision_ids) == len(revisions)
    assert sum(revision.down_revision is None for revision in revisions) == 1
    assert all(
        revision.down_revision is None or isinstance(revision.down_revision, str)
        for revision in revisions
    )
    assert {
        revision.down_revision for revision in revisions if revision.down_revision is not None
    } == revision_ids - expected_migration_heads(MIGRATIONS)


class _Scalars:
    def __init__(self, values: list[str]) -> None:
        self.values = values

    def all(self) -> list[str]:
        return self.values


class _Result:
    def __init__(self, values: list[str]) -> None:
        self.values = values

    def scalars(self) -> _Scalars:
        return _Scalars(self.values)


class _Connection:
    def __init__(self, migration_heads: list[str]) -> None:
        self.migration_heads = migration_heads
        self.statements: list[str] = []

    async def execute(self, statement: object) -> _Result:
        sql = str(statement)
        self.statements.append(sql)
        return _Result(self.migration_heads if "alembic_version" in sql else [])


class _ConnectionContext:
    def __init__(self, connection: _Connection) -> None:
        self.connection = connection

    async def __aenter__(self) -> _Connection:
        return self.connection

    async def __aexit__(self, *_: object) -> None:
        return None


class _Engine:
    def __init__(self, migration_heads: list[str]) -> None:
        self.connection = _Connection(migration_heads)
        self.disposed = False

    def connect(self) -> _ConnectionContext:
        return _ConnectionContext(self.connection)

    async def dispose(self) -> None:
        self.disposed = True


@pytest.mark.asyncio
async def test_database_readiness_checks_connectivity_and_exact_head(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected_head = next(iter(expected_migration_heads(MIGRATIONS)))
    engine = _Engine([expected_head])
    monkeypatch.setattr(readiness, "create_async_engine", lambda *_args, **_kwargs: engine)

    await check_database_readiness("postgresql+asyncpg://unused")

    assert engine.connection.statements == ["SELECT 1", "SELECT version_num FROM alembic_version"]
    assert engine.disposed is True


@pytest.mark.asyncio
async def test_database_readiness_rejects_unmigrated_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _Engine([])
    monkeypatch.setattr(readiness, "create_async_engine", lambda *_args, **_kwargs: engine)

    with pytest.raises(RuntimeError, match="migration head mismatch"):
        await check_database_readiness("postgresql+asyncpg://unused")

    assert engine.disposed is True


def test_compose_starts_backends_only_after_successful_migration() -> None:
    for filename in ("docker-compose.yml", "docker-compose.prod.yml"):
        services = _compose(filename)["services"]
        migrate = services["migrate"]

        assert migrate["command"] == ["alembic", "upgrade", "head"]
        assert migrate["restart"] == "no"
        assert migrate["depends_on"]["db"]["condition"] == "service_healthy"
        assert "ports" not in migrate
        assert "expose" not in migrate
        assert migrate["read_only"] is True
        assert "no-new-privileges:true" in migrate["security_opt"]
        assert "ALL" in migrate["cap_drop"]
        assert migrate["mem_limit"] == "256m"
        assert migrate["cpus"] == "0.25"
        assert migrate["pids_limit"] == 64

        for service_name in ("api", "worker"):
            assert (
                services[service_name]["depends_on"]["migrate"]["condition"]
                == "service_completed_successfully"
            )


def test_compose_healthchecks_are_database_and_migration_aware() -> None:
    for filename in ("docker-compose.yml", "docker-compose.prod.yml"):
        services = _compose(filename)["services"]
        api_healthcheck = " ".join(services["api"]["healthcheck"]["test"])
        worker_healthcheck = services["worker"]["healthcheck"]["test"]

        assert "/readyz" in api_healthcheck
        assert worker_healthcheck == ["CMD", "python", "-m", "app.db.readiness"]


def test_compose_migration_uses_the_same_database_configuration() -> None:
    development = _compose("docker-compose.yml")["services"]
    production = _compose("docker-compose.prod.yml")["services"]

    assert (
        development["migrate"]["environment"]["KCP_DATABASE_URL"]
        == development["api"]["environment"]["KCP_DATABASE_URL"]
    )
    assert (
        production["migrate"]["environment"]["KCP_DATABASE_URL_FILE"]
        == production["api"]["environment"]["KCP_DATABASE_URL_FILE"]
    )
    assert "database_url" in production["migrate"]["secrets"]
    assert production["web"]["environment"]["KCP_INTERNAL_API_BASE_URL"] == "http://api:8000"


def test_development_web_uses_the_dependency_complete_image_stage() -> None:
    development = _compose("docker-compose.yml")["services"]["web"]
    dockerfile = (REPOSITORY_ROOT / "apps" / "web" / "Dockerfile").read_text(encoding="utf-8")

    assert development["build"]["target"] == "development"
    assert "FROM dependencies AS development" in dockerfile
    assert "ENV NODE_ENV=development" in dockerfile


def test_caddy_routes_readiness_to_the_api() -> None:
    caddyfile = (REPOSITORY_ROOT / "Caddyfile").read_text(encoding="utf-8")

    assert "@backend path" in caddyfile
    assert "/healthz /readyz /metrics" in caddyfile


def test_web_image_includes_the_shared_contract_workspace() -> None:
    dockerfile = (REPOSITORY_ROOT / "apps" / "web" / "Dockerfile").read_text(encoding="utf-8")

    assert "COPY packages/contracts packages/contracts" in dockerfile
    assert (
        "COPY --chown=node:node packages/contracts/package.json packages/contracts/package.json"
    ) in dockerfile
    assert "COPY --chown=node:node packages/contracts/src packages/contracts/src" in dockerfile
