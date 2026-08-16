from __future__ import annotations

import copy
import uuid
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol, TypeVar

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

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
from app.access.repository import AccessRepositoryQueries
from app.db.enums import CompileState
from app.db.models import (
    AuditEvent,
    CompileJob,
    ContributionGrant,
    GroupBrain,
    GroupBrainVersion,
    GroupMembership,
    OAuthState,
    PersonalApiToken,
    PersonalBrain,
    Session,
    User,
    VaultSource,
)


@dataclass(slots=True)
class AccessSnapshot:
    users: dict[uuid.UUID, UserRecord] = field(default_factory=dict)
    sessions: dict[uuid.UUID, SessionRecord] = field(default_factory=dict)
    personal_tokens: dict[uuid.UUID, PersonalTokenRecord] = field(default_factory=dict)
    oauth_states: dict[bytes, OAuthStateRecord] = field(default_factory=dict)
    vaults: dict[uuid.UUID, VaultRecord] = field(default_factory=dict)
    groups: dict[uuid.UUID, GroupRecord] = field(default_factory=dict)
    memberships: dict[uuid.UUID, MembershipRecord] = field(default_factory=dict)
    grants: dict[uuid.UUID, GrantRecord] = field(default_factory=dict)
    versions: dict[uuid.UUID, VersionRecord] = field(default_factory=dict)
    compile_jobs: dict[uuid.UUID, CompileJobRecord] = field(default_factory=dict)
    audit_events: list[AuditRecord] = field(default_factory=list)


class AccessStore(Protocol):
    def transaction(self) -> AbstractAsyncContextManager[object]: ...

    async def load(self) -> AccessSnapshot: ...

    async def save(
        self,
        snapshot: AccessSnapshot,
        *,
        baseline: AccessSnapshot,
    ) -> None: ...


class SqlAlchemyAccessRepository(AccessRepositoryQueries):
    """Request-scoped snapshot/UoW backed by PostgreSQL through SQLAlchemy."""

    def __init__(self, store: AccessStore) -> None:
        self.store = store
        self._install(AccessSnapshot())

    @classmethod
    def from_session(cls, session: AsyncSession) -> SqlAlchemyAccessRepository:
        return cls(SqlAlchemyAccessStore(session))

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[SqlAlchemyAccessRepository]:
        async with self.store.transaction():
            loaded = await self.store.load()
            self._install(copy.deepcopy(loaded))
            try:
                yield self
                await self.store.save(
                    self._snapshot(),
                    baseline=loaded,
                )
            except Exception:
                self._install(AccessSnapshot())
                raise

    def _install(self, snapshot: AccessSnapshot) -> None:
        self.users = snapshot.users
        self.sessions = snapshot.sessions
        self.personal_tokens = snapshot.personal_tokens
        self.oauth_states = snapshot.oauth_states
        self.vaults = snapshot.vaults
        self.groups = snapshot.groups
        self.memberships = snapshot.memberships
        self.grants = snapshot.grants
        self.versions = snapshot.versions
        self.compile_jobs = snapshot.compile_jobs
        self.audit_events = snapshot.audit_events

    def _snapshot(self) -> AccessSnapshot:
        return AccessSnapshot(
            users=self.users,
            sessions=self.sessions,
            personal_tokens=self.personal_tokens,
            oauth_states=self.oauth_states,
            vaults=self.vaults,
            groups=self.groups,
            memberships=self.memberships,
            grants=self.grants,
            versions=self.versions,
            compile_jobs=self.compile_jobs,
            audit_events=self.audit_events,
        )


ModelT = TypeVar("ModelT")


def group_advisory_key(group_id: uuid.UUID) -> int:
    """Canonical signed PostgreSQL advisory key for Group-scoped mutations."""

    return int.from_bytes(group_id.bytes[:8], "big", signed=True)


class SqlAlchemyAccessStore:
    _ACCESS_UOW_LOCK = 4_752_791_019_101

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[None]:
        async with self.session.begin():
            # The MVP service mutates a cohesive access snapshot. Serialize those
            # short UoWs across API processes so a concurrent snapshot cannot
            # overwrite a newer policy epoch or one-time OAuth consumption.
            await self.session.execute(
                text("SELECT pg_advisory_xact_lock(:lock_key)"),
                {"lock_key": self._ACCESS_UOW_LOCK},
            )
            yield

    async def load(self) -> AccessSnapshot:
        users = (await self.session.scalars(select(User))).all()
        sessions = (await self.session.scalars(select(Session))).all()
        tokens = (await self.session.scalars(select(PersonalApiToken))).all()
        oauth_states = (await self.session.scalars(select(OAuthState))).all()
        vault_rows = (
            await self.session.execute(
                select(VaultSource, PersonalBrain.owner_id).join(
                    PersonalBrain,
                    PersonalBrain.id == VaultSource.personal_brain_id,
                )
            )
        ).all()
        groups = (await self.session.scalars(select(GroupBrain))).all()
        memberships = (await self.session.scalars(select(GroupMembership))).all()
        grants = (await self.session.scalars(select(ContributionGrant))).all()
        versions = (await self.session.scalars(select(GroupBrainVersion))).all()
        jobs = (await self.session.scalars(select(CompileJob))).all()
        audits = (await self.session.scalars(select(AuditEvent))).all()
        return AccessSnapshot(
            users={item.id: self._user_record(item) for item in users},
            sessions={item.id: self._session_record(item) for item in sessions},
            personal_tokens={item.id: self._token_record(item) for item in tokens},
            oauth_states={item.state_hash: self._oauth_record(item) for item in oauth_states},
            vaults={item.id: self._vault_record(item, owner_id) for item, owner_id in vault_rows},
            groups={item.id: self._group_record(item) for item in groups},
            memberships={item.id: self._membership_record(item) for item in memberships},
            grants={item.id: self._grant_record(item) for item in grants},
            versions={item.id: self._version_record(item) for item in versions},
            compile_jobs={item.id: self._job_record(item) for item in jobs},
            audit_events=[self._audit_record(item) for item in audits],
        )

    async def save(
        self,
        snapshot: AccessSnapshot,
        *,
        baseline: AccessSnapshot,
    ) -> None:
        await self._save_users(snapshot)
        await self.session.flush()
        await self._save_auth(snapshot, frozenset(baseline.oauth_states))
        await self._save_vaults(snapshot, baseline)
        dirty_group_ids = self._dirty_group_ids(snapshot, baseline)
        await self._lock_groups(dirty_group_ids)
        await self._save_groups(snapshot, baseline)
        await self.session.flush()
        await self._save_memberships(snapshot)
        await self.session.flush()
        await self._save_grants(snapshot)
        await self._supersede_stale_inflight(snapshot, baseline)
        await self._save_versions(snapshot, baseline)
        await self.session.flush()
        await self._save_jobs(snapshot, baseline)
        await self._save_audits(snapshot)
        await self.session.flush()

    @staticmethod
    def _dirty_group_ids(
        snapshot: AccessSnapshot,
        baseline: AccessSnapshot,
    ) -> tuple[uuid.UUID, ...]:
        dirty = {
            group_id
            for group_id, item in snapshot.groups.items()
            if baseline.groups.get(group_id) != item
        }
        dirty.update(
            item.group_id
            for version_id, item in snapshot.versions.items()
            if baseline.versions.get(version_id) != item
        )
        dirty.update(
            item.group_id
            for job_id, item in snapshot.compile_jobs.items()
            if baseline.compile_jobs.get(job_id) != item
        )
        return tuple(sorted(dirty, key=str))

    async def _lock_groups(self, group_ids: tuple[uuid.UUID, ...]) -> None:
        for group_id in group_ids:
            # Compiler snapshot and activation phases take this same xact lock.
            # External LLM/MCP work runs without it, so policy writes can revoke
            # immediately and make the final activation check supersede the job.
            await self.session.execute(
                text("SELECT pg_advisory_xact_lock(:lock_key)"),
                {"lock_key": group_advisory_key(group_id)},
            )
            await self.session.execute(
                select(GroupBrain.id).where(GroupBrain.id == group_id).with_for_update()
            )

    async def _save_users(self, snapshot: AccessSnapshot) -> None:
        for item in snapshot.users.values():
            model = await self._get_or_create(
                User,
                item.id,
                id=item.id,
                login=item.login,
                display_name=item.display_name,
                created_at=item.created_at,
            )
            model.github_id = item.github_id
            model.login = item.login
            model.display_name = item.display_name
            model.avatar_url = item.avatar_url
            model.is_demo = item.is_demo

    async def _save_auth(
        self,
        snapshot: AccessSnapshot,
        loaded_oauth_states: frozenset[bytes],
    ) -> None:
        for session_item in snapshot.sessions.values():
            session_model = await self._get_or_create(
                Session,
                session_item.id,
                id=session_item.id,
                user_id=session_item.user_id,
                token_hash=session_item.token_hash,
                expires_at=session_item.expires_at,
                created_at=session_item.created_at,
            )
            session_model.user_id = session_item.user_id
            session_model.token_hash = session_item.token_hash
            session_model.expires_at = session_item.expires_at
            session_model.revoked_at = session_item.revoked_at
        for token_item in snapshot.personal_tokens.values():
            token_model = await self._get_or_create(
                PersonalApiToken,
                token_item.id,
                id=token_item.id,
                user_id=token_item.user_id,
                name=token_item.name,
                token_prefix=token_item.token_prefix,
                token_hash=token_item.token_hash,
                created_at=token_item.created_at,
            )
            token_model.user_id = token_item.user_id
            token_model.name = token_item.name
            token_model.token_prefix = token_item.token_prefix
            token_model.token_hash = token_item.token_hash
            token_model.expires_at = token_item.expires_at
            token_model.last_used_at = token_item.last_used_at
            token_model.revoked_at = token_item.revoked_at
        deleted = loaded_oauth_states - snapshot.oauth_states.keys()
        for state_hash in deleted:
            oauth_model = await self.session.get(OAuthState, state_hash)
            if oauth_model is not None:
                await self.session.delete(oauth_model)
        for oauth_item in snapshot.oauth_states.values():
            oauth_model = await self._get_or_create(
                OAuthState,
                oauth_item.state_hash,
                state_hash=oauth_item.state_hash,
                return_to=oauth_item.return_to,
                expires_at=oauth_item.expires_at,
            )
            oauth_model.return_to = oauth_item.return_to
            oauth_model.expires_at = oauth_item.expires_at

    async def _save_vaults(
        self,
        snapshot: AccessSnapshot,
        baseline: AccessSnapshot,
    ) -> None:
        dirty_vaults = {
            vault_id: item
            for vault_id, item in snapshot.vaults.items()
            if baseline.vaults.get(vault_id) != item
        }
        if not dirty_vaults:
            return
        brains = {
            item.owner_id: item
            for item in (await self.session.scalars(select(PersonalBrain))).all()
        }
        for item in dirty_vaults.values():
            brain = brains.get(item.owner_id)
            if brain is None:
                brain = PersonalBrain(id=uuid.uuid4(), owner_id=item.owner_id)
                self.session.add(brain)
                brains[item.owner_id] = brain
                await self.session.flush()
            model = await self._get_or_create(
                VaultSource,
                item.id,
                id=item.id,
                personal_brain_id=brain.id,
                alias=item.alias,
                created_at=item.created_at,
            )
            model.personal_brain_id = brain.id
            model.alias = item.alias
            # Vault sync exclusively owns HEAD for an existing VaultSource.
            # New access-created Vaults have no server revision yet.
            if item.id not in baseline.vaults:
                model.head_revision_id = None

    async def _save_groups(
        self,
        snapshot: AccessSnapshot,
        baseline: AccessSnapshot,
    ) -> None:
        for item_id, item in snapshot.groups.items():
            previous = baseline.groups.get(item_id)
            if previous == item:
                continue
            if previous is None:
                self.session.add(
                    GroupBrain(
                        id=item.id,
                        slug=item.slug,
                        name=item.name,
                        description=item.description,
                        owner_id=item.owner_id,
                        policy_epoch=item.policy_epoch,
                        is_public=item.is_public,
                        live_version_id=None,
                        created_at=item.created_at,
                    )
                )
                continue
            values: dict[str, object] = {}
            for attribute in ("slug", "name", "description", "owner_id", "is_public"):
                value = getattr(item, attribute)
                if value != getattr(previous, attribute):
                    values[attribute] = value
            statement = update(GroupBrain).where(GroupBrain.id == item.id)
            if item.policy_epoch != previous.policy_epoch:
                statement = statement.where(GroupBrain.policy_epoch == previous.policy_epoch)
                values["policy_epoch"] = item.policy_epoch
            if values:
                await self.session.execute(statement.values(**values))

    async def _supersede_stale_inflight(
        self,
        snapshot: AccessSnapshot,
        baseline: AccessSnapshot,
    ) -> None:
        for group_id, item in snapshot.groups.items():
            previous = baseline.groups.get(group_id)
            if previous is None or previous.policy_epoch == item.policy_epoch:
                continue
            stale_versions = select(GroupBrainVersion.id).where(
                GroupBrainVersion.group_brain_id == group_id,
                GroupBrainVersion.policy_epoch != item.policy_epoch,
                GroupBrainVersion.state.in_((CompileState.BUILDING, CompileState.VALIDATING)),
            )
            await self.session.execute(
                update(CompileJob)
                .where(
                    CompileJob.group_brain_id == group_id,
                    CompileJob.group_version_id.in_(stale_versions),
                    CompileJob.state.in_(
                        (
                            CompileState.QUEUED,
                            CompileState.BUILDING,
                            CompileState.VALIDATING,
                        )
                    ),
                )
                .values(state=CompileState.SUPERSEDED)
            )
            await self.session.execute(
                update(GroupBrainVersion)
                .where(GroupBrainVersion.id.in_(stale_versions))
                .values(state=CompileState.SUPERSEDED)
            )

    async def _save_versions(
        self,
        snapshot: AccessSnapshot,
        baseline: AccessSnapshot,
    ) -> None:
        for item_id, item in snapshot.versions.items():
            previous = baseline.versions.get(item_id)
            if previous == item:
                continue
            if previous is None:
                self.session.add(
                    GroupBrainVersion(
                        id=item.id,
                        group_brain_id=item.group_id,
                        sequence=item.sequence,
                        state=item.state,
                        policy_epoch=item.policy_epoch,
                        input_checksum=item.input_checksum,
                        model_ids=dict(item.model_ids),
                        prompt_version=item.prompt_version,
                        chunker_version=item.chunker_version,
                        scoring_version=item.scoring_version,
                        degraded_engines=[],
                        created_at=item.created_at,
                    )
                )
                continue
            if previous.state is CompileState.QUEUED and item.state is CompileState.QUEUED:
                await self.session.execute(
                    update(GroupBrainVersion)
                    .where(
                        GroupBrainVersion.id == item.id,
                        GroupBrainVersion.state == CompileState.QUEUED,
                        GroupBrainVersion.policy_epoch == previous.policy_epoch,
                    )
                    .values(
                        policy_epoch=item.policy_epoch,
                        input_checksum=item.input_checksum,
                        model_ids=dict(item.model_ids),
                        prompt_version=item.prompt_version,
                        chunker_version=item.chunker_version,
                        scoring_version=item.scoring_version,
                    )
                )
            elif (
                previous.state in {CompileState.BUILDING, CompileState.VALIDATING}
                and item.state is CompileState.SUPERSEDED
            ):
                await self.session.execute(
                    update(GroupBrainVersion)
                    .where(
                        GroupBrainVersion.id == item.id,
                        GroupBrainVersion.state == previous.state,
                        GroupBrainVersion.policy_epoch == previous.policy_epoch,
                    )
                    .values(state=CompileState.SUPERSEDED)
                )

    async def _save_jobs(
        self,
        snapshot: AccessSnapshot,
        baseline: AccessSnapshot,
    ) -> None:
        for item_id, item in snapshot.compile_jobs.items():
            previous = baseline.compile_jobs.get(item_id)
            if previous == item:
                continue
            if previous is None:
                self.session.add(
                    CompileJob(
                        id=item.id,
                        group_brain_id=item.group_id,
                        group_version_id=item.version_id,
                        state=item.state,
                        attempt=item.attempt,
                        available_at=item.available_at,
                        deduplication_key=item.deduplication_key,
                        created_at=item.created_at,
                    )
                )
                continue
            if previous.state is CompileState.QUEUED and item.state is CompileState.QUEUED:
                await self.session.execute(
                    update(CompileJob)
                    .where(
                        CompileJob.id == item.id,
                        CompileJob.state == CompileState.QUEUED,
                        CompileJob.attempt == previous.attempt,
                    )
                    .values(
                        available_at=item.available_at,
                        deduplication_key=item.deduplication_key,
                    )
                )
            elif (
                previous.state
                in {CompileState.QUEUED, CompileState.BUILDING, CompileState.VALIDATING}
                and item.state is CompileState.SUPERSEDED
            ):
                await self.session.execute(
                    update(CompileJob)
                    .where(
                        CompileJob.id == item.id,
                        CompileJob.state == previous.state,
                        CompileJob.attempt == previous.attempt,
                    )
                    .values(state=CompileState.SUPERSEDED)
                )

    async def _save_memberships(self, snapshot: AccessSnapshot) -> None:
        for item in snapshot.memberships.values():
            model = await self._get_or_create(
                GroupMembership,
                item.id,
                id=item.id,
                group_brain_id=item.group_id,
                user_id=item.user_id,
                role=item.role,
                state=item.state,
                request_message=item.request_message,
                created_at=item.created_at,
            )
            model.group_brain_id = item.group_id
            model.user_id = item.user_id
            model.role = item.role
            model.state = item.state
            model.request_message = item.request_message
            model.decided_by_id = item.decided_by_id
            model.decided_at = item.decided_at

    async def _save_grants(self, snapshot: AccessSnapshot) -> None:
        for item in snapshot.grants.values():
            model = await self._get_or_create(
                ContributionGrant,
                item.id,
                id=item.id,
                group_brain_id=item.group_id,
                vault_source_id=item.vault_id,
                membership_id=item.membership_id,
                state=item.state,
                request_message=item.request_message,
                policy_epoch=item.policy_epoch,
                created_at=item.created_at,
            )
            model.group_brain_id = item.group_id
            model.vault_source_id = item.vault_id
            model.membership_id = item.membership_id
            model.state = item.state
            model.request_message = item.request_message
            model.approved_revision_id = item.approved_revision_id
            model.policy_epoch = item.policy_epoch
            model.decided_by_id = item.decided_by_id
            model.decided_at = item.decided_at

    async def _save_audits(self, snapshot: AccessSnapshot) -> None:
        for item in snapshot.audit_events:
            model = await self.session.get(AuditEvent, item.id)
            if model is not None:
                continue
            self.session.add(
                AuditEvent(
                    id=item.id,
                    actor_user_id=item.actor_user_id,
                    group_brain_id=item.group_id,
                    action=item.action,
                    resource_type=item.resource_type,
                    resource_id=item.resource_id,
                    policy_epoch=item.policy_epoch,
                    details=dict(item.details),
                    occurred_at=item.occurred_at,
                )
            )

    async def _get_or_create(
        self,
        model_type: type[ModelT],
        identity: object,
        **values: object,
    ) -> ModelT:
        model = await self.session.get(model_type, identity)
        if model is None:
            model = model_type(**values)
            self.session.add(model)
        return model

    @staticmethod
    def _user_record(item: User) -> UserRecord:
        return UserRecord(
            item.id,
            item.login,
            item.display_name,
            item.created_at,
            item.github_id,
            item.avatar_url,
            item.is_demo,
        )

    @staticmethod
    def _session_record(item: Session) -> SessionRecord:
        return SessionRecord(
            item.id,
            item.user_id,
            item.token_hash,
            item.created_at,
            item.expires_at,
            item.revoked_at,
        )

    @staticmethod
    def _token_record(item: PersonalApiToken) -> PersonalTokenRecord:
        return PersonalTokenRecord(
            item.id,
            item.user_id,
            item.name,
            item.token_prefix,
            item.token_hash,
            item.created_at,
            item.expires_at,
            item.last_used_at,
            item.revoked_at,
        )

    @staticmethod
    def _oauth_record(item: OAuthState) -> OAuthStateRecord:
        return OAuthStateRecord(item.state_hash, item.return_to, item.expires_at)

    @staticmethod
    def _vault_record(item: VaultSource, owner_id: uuid.UUID) -> VaultRecord:
        return VaultRecord(
            item.id,
            owner_id,
            item.alias,
            item.created_at,
            item.head_revision_id,
        )

    @staticmethod
    def _group_record(item: GroupBrain) -> GroupRecord:
        return GroupRecord(
            item.id,
            item.slug,
            item.name,
            item.description,
            item.owner_id,
            item.created_at,
            item.policy_epoch,
            item.live_version_id,
            item.is_public,
        )

    @staticmethod
    def _membership_record(item: GroupMembership) -> MembershipRecord:
        return MembershipRecord(
            item.id,
            item.group_brain_id,
            item.user_id,
            item.role,
            item.state,
            item.request_message,
            item.created_at,
            item.decided_by_id,
            item.decided_at,
        )

    @staticmethod
    def _grant_record(item: ContributionGrant) -> GrantRecord:
        return GrantRecord(
            item.id,
            item.group_brain_id,
            item.vault_source_id,
            item.membership_id,
            item.state,
            item.request_message,
            item.policy_epoch,
            item.created_at,
            item.approved_revision_id,
            item.decided_by_id,
            item.decided_at,
        )

    @staticmethod
    def _version_record(item: GroupBrainVersion) -> VersionRecord:
        return VersionRecord(
            id=item.id,
            group_id=item.group_brain_id,
            sequence=item.sequence,
            state=item.state,
            policy_epoch=item.policy_epoch,
            input_checksum=item.input_checksum,
            created_at=item.created_at,
            model_ids=dict(item.model_ids),
            prompt_version=item.prompt_version,
            chunker_version=item.chunker_version,
            scoring_version=item.scoring_version,
            health_score=item.health_score,
            knowledge_dna=item.knowledge_dna,
            degraded_engines=list(item.degraded_engines),
            ready_at=item.ready_at,
        )

    @staticmethod
    def _job_record(item: CompileJob) -> CompileJobRecord:
        return CompileJobRecord(
            item.id,
            item.group_brain_id,
            item.group_version_id,
            item.state,
            item.attempt,
            item.available_at,
            item.created_at,
            item.deduplication_key,
        )

    @staticmethod
    def _audit_record(item: AuditEvent) -> AuditRecord:
        return AuditRecord(
            item.id,
            item.actor_user_id,
            item.group_brain_id,
            item.action,
            item.resource_type,
            item.resource_id,
            item.policy_epoch,
            dict(item.details),
            item.occurred_at,
        )

    @staticmethod
    def utcnow() -> datetime:
        return datetime.now(UTC)
