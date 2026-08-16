from __future__ import annotations

import copy
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.access.auth_service import AuthService
from app.access.github import GithubIdentity
from app.access.governance_service import GovernanceService
from app.access.records import (
    AuditRecord,
    CompileJobRecord,
    GrantRecord,
    GroupRecord,
    MembershipRecord,
    OAuthStateRecord,
    PersonalTokenRecord,
    SessionRecord,
    UserRecord,
    VaultRecord,
    VersionRecord,
)
from app.access.sqlalchemy_repository import (
    AccessSnapshot,
    SqlAlchemyAccessRepository,
    SqlAlchemyAccessStore,
)
from app.config import Settings
from app.db.enums import CompileState, GrantState, MembershipRole, MembershipState
from app.db.models import (
    GroupBrain,
    GroupBrainVersion,
    OAuthState,
    PersonalBrain,
    User,
    VaultSource,
)
from app.main import create_app
from app.schemas.group import GroupCreate
from app.vault_sync.object_store import ContentAddressedObjectStore


class FakeStore:
    def __init__(self, snapshot: AccessSnapshot | None = None) -> None:
        self.snapshot = copy.deepcopy(snapshot or AccessSnapshot())
        self.fail_save = False

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[None]:
        before = copy.deepcopy(self.snapshot)
        try:
            yield
        except Exception:
            self.snapshot = before
            raise

    async def load(self) -> AccessSnapshot:
        return copy.deepcopy(self.snapshot)

    async def save(
        self,
        snapshot: AccessSnapshot,
        *,
        baseline: AccessSnapshot,
    ) -> None:
        del baseline
        if self.fail_save:
            raise RuntimeError("database write failed")
        self.snapshot = copy.deepcopy(snapshot)


class FakeGithub:
    def authorization_url(self, state: str) -> str:
        return f"https://github.test/authorize?state={state}"

    async def exchange(self, code: str) -> GithubIdentity:
        assert code == "valid-code"
        return GithubIdentity(42, "octocat", "The Octocat", None)


def u(value: int) -> uuid.UUID:
    return uuid.UUID(int=value)


@pytest.mark.asyncio
async def test_snapshot_persists_every_access_record_across_repository_restart() -> None:
    now = datetime(2026, 8, 16, tzinfo=UTC)
    store = FakeStore()
    first = SqlAlchemyAccessRepository(store)
    async with first.transaction():
        first.users[u(1)] = UserRecord(u(1), "minji", "Minji", now)
        first.sessions[u(2)] = SessionRecord(u(2), u(1), b"s" * 32, now, now + timedelta(hours=1))
        first.personal_tokens[u(3)] = PersonalTokenRecord(
            u(3), u(1), "Obsidian", "gbp_prefix", b"t" * 32, now
        )
        first.oauth_states[b"o" * 32] = OAuthStateRecord(
            b"o" * 32, "/groups/on-prem", now + timedelta(minutes=10)
        )
        first.vaults[u(4)] = VaultRecord(u(4), u(1), "Minji Vault", now, u(40))
        first.groups[u(5)] = GroupRecord(u(5), "on-prem", "On-Prem", "Ops", u(1), now, 3, u(8))
        first.memberships[u(6)] = MembershipRecord(
            u(6),
            u(5),
            u(1),
            MembershipRole.OWNER,
            MembershipState.ACTIVE,
            "",
            now,
            u(1),
            now,
        )
        first.grants[u(7)] = GrantRecord(
            u(7), u(5), u(4), u(6), GrantState.ACTIVE, "", 3, now, u(40), u(1), now
        )
        first.versions[u(8)] = VersionRecord(u(8), u(5), 1, CompileState.READY, 3, "a" * 64, now)
        first.compile_jobs[u(9)] = CompileJobRecord(
            u(9), u(5), u(8), CompileState.READY, 1, now, now, "policy:3"
        )
        first.audit_events.append(
            AuditRecord(u(10), u(1), u(5), "seeded", "group", u(5), 3, {}, now)
        )

    restarted = SqlAlchemyAccessRepository(store)
    async with restarted.transaction():
        assert restarted.user_by_login("minji") is not None
        assert restarted.vaults[u(4)].owner_id == u(1)
        assert restarted.groups[u(5)].live_version_id == u(8)
        assert restarted.active_grants(u(5))[0].vault_id == u(4)
        assert restarted.versions[u(8)].state is CompileState.READY
        assert restarted.compile_jobs[u(9)].deduplication_key == "policy:3"
        assert restarted.audit_events[0].action == "seeded"
        assert b"o" * 32 in restarted.oauth_states


@pytest.mark.asyncio
async def test_uow_rollback_does_not_leak_partial_state() -> None:
    store = FakeStore()
    repository = SqlAlchemyAccessRepository(store)
    with pytest.raises(RuntimeError, match="abort"):
        async with repository.transaction():
            repository.users[u(1)] = UserRecord(u(1), "partial", "Partial", datetime.now(UTC))
            raise RuntimeError("abort")
    restarted = SqlAlchemyAccessRepository(store)
    async with restarted.transaction():
        assert restarted.users == {}

    store.fail_save = True
    with pytest.raises(RuntimeError, match="database write failed"):
        async with restarted.transaction():
            restarted.users[u(2)] = UserRecord(u(2), "failed", "Failed", datetime.now(UTC))
    store.fail_save = False
    final = SqlAlchemyAccessRepository(store)
    async with final.transaction():
        assert final.users == {}


@pytest.mark.asyncio
async def test_auth_oauth_session_token_and_group_survive_service_restart() -> None:
    store = FakeStore()
    settings = Settings(_env_file=None, demo_mode=False)
    first_auth = AuthService(SqlAlchemyAccessRepository(store), settings, FakeGithub())
    location = await first_auth.start_github("/groups/on-prem")
    state = parse_qs(urlsplit(location).query)["state"][0]

    restarted_auth = AuthService(SqlAlchemyAccessRepository(store), settings, FakeGithub())
    user, raw_session, _, return_to = await restarted_auth.finish_github("valid-code", state)
    assert return_to == "/groups/on-prem"
    token, raw_token = await restarted_auth.create_personal_token(user, "Obsidian", None)

    governance = GovernanceService(SqlAlchemyAccessRepository(store))
    group = await governance.create_group(
        user,
        GroupCreate(slug="on-prem", name="On-Prem", description="Ops"),
    )

    final_auth = AuthService(SqlAlchemyAccessRepository(store), settings, FakeGithub())
    assert (await final_auth.authenticate_session(raw_session)).id == user.id
    assert (await final_auth.authenticate_bearer(raw_token)).id == user.id
    final_governance = GovernanceService(SqlAlchemyAccessRepository(store))
    assert (await final_governance.get_public_group("on-prem")).id == group.id
    assert token.id in store.snapshot.personal_tokens
    assert store.snapshot.oauth_states == {}
    assert store.snapshot.audit_events[-1].action == "group.created"


class Rows:
    def __init__(self, values: list[Any]) -> None:
        self.values = values

    def all(self) -> list[Any]:
        return self.values


class LoadSession:
    def __init__(self, vault_rows: list[tuple[VaultSource, uuid.UUID]]) -> None:
        self.vault_rows = vault_rows
        self.executed_statement: Any = None

    async def scalars(self, statement: Any) -> Rows:
        del statement
        return Rows([])

    async def execute(self, statement: Any) -> Rows:
        self.executed_statement = statement
        return Rows(self.vault_rows)


@pytest.mark.asyncio
async def test_vault_owner_mapping_is_loaded_through_personal_brain_join() -> None:
    now = datetime.now(UTC)
    vault = VaultSource(
        id=u(4),
        personal_brain_id=u(3),
        alias="Owned Vault",
        head_revision_id=None,
        created_at=now,
    )
    fake = LoadSession([(vault, u(1))])
    store = SqlAlchemyAccessStore(cast(AsyncSession, fake))
    snapshot = await store.load()

    assert snapshot.vaults[u(4)].owner_id == u(1)
    sql = str(fake.executed_statement).lower()
    assert "join personal_brains" in sql
    assert "personal_brains.owner_id" in sql


class SaveSession:
    def __init__(self) -> None:
        self.rows: dict[tuple[type[object], object], object] = {}
        self.executed: list[tuple[Any, dict[str, object] | None]] = []

    async def get(self, model_type: type[Any], identity: object) -> Any | None:
        return self.rows.get((model_type, identity))

    def add(self, model: Any) -> None:
        identity = getattr(model, "state_hash", getattr(model, "id", None))
        self.rows[(type(model), identity)] = model

    async def delete(self, model: Any) -> None:
        identity = getattr(model, "state_hash", getattr(model, "id", None))
        self.rows.pop((type(model), identity), None)

    async def flush(self) -> None:
        return None

    async def scalars(self, statement: Any) -> Rows:
        entity = statement.column_descriptions[0]["entity"]
        return Rows([value for (model_type, _), value in self.rows.items() if model_type is entity])

    async def execute(
        self,
        statement: Any,
        parameters: dict[str, object] | None = None,
    ) -> Rows:
        self.executed.append((statement, parameters))
        return Rows([])


@pytest.mark.asyncio
async def test_sql_store_maps_snapshot_to_orm_rows() -> None:
    now = datetime.now(UTC)
    snapshot = AccessSnapshot(
        users={u(1): UserRecord(u(1), "alice", "Alice", now)},
        oauth_states={
            b"o" * 32: OAuthStateRecord(b"o" * 32, "/groups/on-prem", now + timedelta(minutes=5))
        },
        vaults={u(4): VaultRecord(u(4), u(1), "Alice Vault", now)},
        groups={u(5): GroupRecord(u(5), "on-prem", "On-Prem", "Ops", u(1), now)},
    )
    fake = SaveSession()
    store = SqlAlchemyAccessStore(cast(AsyncSession, fake))
    await store.save(snapshot, baseline=AccessSnapshot())

    assert isinstance(fake.rows[(User, u(1))], User)
    assert isinstance(fake.rows[(OAuthState, b"o" * 32)], OAuthState)
    brain = next(value for (kind, _), value in fake.rows.items() if kind is PersonalBrain)
    vault = cast(VaultSource, fake.rows[(VaultSource, u(4))])
    assert vault.personal_brain_id == brain.id
    assert isinstance(fake.rows[(GroupBrain, u(5))], GroupBrain)


@pytest.mark.asyncio
async def test_unrelated_auth_save_preserves_worker_owned_live_version_head_and_state() -> None:
    now = datetime.now(UTC)
    baseline = AccessSnapshot(
        vaults={u(4): VaultRecord(u(4), u(1), "Alice Vault", now, u(40))},
        groups={u(5): GroupRecord(u(5), "on-prem", "On-Prem", "Ops", u(1), now, 1, u(8))},
        versions={
            u(8): VersionRecord(u(8), u(5), 1, CompileState.BUILDING, 1, "a" * 64, now)
        },
        compile_jobs={
            u(9): CompileJobRecord(
                u(9), u(5), u(8), CompileState.BUILDING, 1, now, now, "policy:1"
            )
        },
    )
    snapshot = copy.deepcopy(baseline)
    snapshot.sessions[u(2)] = SessionRecord(
        u(2), u(1), b"s" * 32, now, now + timedelta(hours=1)
    )
    fake = SaveSession()
    concurrent_group = GroupBrain(
        id=u(5),
        slug="on-prem",
        name="On-Prem",
        description="Ops",
        owner_id=u(1),
        policy_epoch=1,
        live_version_id=u(80),
        is_public=True,
        created_at=now,
    )
    concurrent_version = GroupBrainVersion(
        id=u(8),
        group_brain_id=u(5),
        sequence=1,
        state=CompileState.READY,
        policy_epoch=1,
        input_checksum="a" * 64,
        model_ids={},
        prompt_version="claims-v1",
        chunker_version="markdown-v1",
        scoring_version="rrf-rerank-v1",
        degraded_engines=[],
        created_at=now,
    )
    concurrent_vault = VaultSource(
        id=u(4),
        personal_brain_id=u(3),
        alias="Alice Vault",
        head_revision_id=u(400),
        created_at=now,
    )
    fake.add(concurrent_group)
    fake.add(concurrent_version)
    fake.add(concurrent_vault)

    await SqlAlchemyAccessStore(cast(AsyncSession, fake)).save(snapshot, baseline=baseline)

    assert concurrent_group.live_version_id == u(80)
    assert concurrent_version.state is CompileState.READY
    assert concurrent_vault.head_revision_id == u(400)
    assert fake.executed == []


@pytest.mark.asyncio
async def test_policy_change_locks_group_and_conditionally_supersedes_inflight_work() -> None:
    now = datetime.now(UTC)
    baseline = AccessSnapshot(
        groups={u(5): GroupRecord(u(5), "on-prem", "On-Prem", "Ops", u(1), now, 1)},
        versions={
            u(8): VersionRecord(u(8), u(5), 1, CompileState.BUILDING, 1, "a" * 64, now)
        },
        compile_jobs={
            u(9): CompileJobRecord(
                u(9), u(5), u(8), CompileState.BUILDING, 1, now, now, "policy:1"
            )
        },
    )
    snapshot = copy.deepcopy(baseline)
    snapshot.groups[u(5)].policy_epoch = 2
    snapshot.versions[u(8)].state = CompileState.SUPERSEDED
    snapshot.compile_jobs[u(9)].state = CompileState.SUPERSEDED
    fake = SaveSession()

    await SqlAlchemyAccessStore(cast(AsyncSession, fake)).save(snapshot, baseline=baseline)

    statements = [str(statement).lower() for statement, _ in fake.executed]
    parameters = [parameters for _, parameters in fake.executed]
    expected_key = int.from_bytes(u(5).bytes[:8], "big", signed=True)
    assert any(
        "pg_advisory_xact_lock" in sql and values == {"lock_key": expected_key}
        for sql, values in zip(statements, parameters, strict=True)
    )
    assert any("for update" in sql and "group_brains" in sql for sql in statements)
    version_updates = [sql for sql in statements if sql.startswith("update group_brain_versions")]
    job_updates = [sql for sql in statements if sql.startswith("update compile_jobs")]
    assert any("state in" in sql and "policy_epoch !=" in sql for sql in version_updates)
    assert any("state =" in sql and "policy_epoch =" in sql for sql in version_updates)
    assert any("state in" in sql and "group_version_id in" in sql for sql in job_updates)
    assert any("state =" in sql and "attempt =" in sql for sql in job_updates)


def test_production_app_defers_sql_connections_until_request(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    import app.api.dependencies as dependencies

    called = False

    def fail_if_called() -> None:
        nonlocal called
        called = True
        raise AssertionError("session factory opened during app composition")

    monkeypatch.setattr(dependencies, "get_session_factory", fail_if_called)
    application = create_app(
        settings=Settings(_env_file=None, environment="production", demo_mode=False),
        object_store=ContentAddressedObjectStore(tmp_path / "objects"),
    )

    assert called is False
    assert application.state.auth_service is None
    assert application.state.governance_service is None
    assert application.state.access_repository is None


def test_oauth_state_migration_is_chained_and_registered() -> None:
    migration = (
        Path(__file__).parents[2] / "migrations" / "versions" / "20260816_0002_oauth_states.py"
    ).read_text(encoding="utf-8")
    assert 'down_revision: str | None = "20260815_0001"' in migration
    assert '"oauth_states"' in migration
    assert "ix_oauth_states_expires_at" in migration
