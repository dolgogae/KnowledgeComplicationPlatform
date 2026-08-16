from __future__ import annotations

import asyncio
import copy
import uuid
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import UTC, datetime
from typing import Protocol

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
from app.db.enums import GrantState, MembershipState


class AccessRepository(Protocol):
    users: dict[uuid.UUID, UserRecord]
    sessions: dict[uuid.UUID, SessionRecord]
    personal_tokens: dict[uuid.UUID, PersonalTokenRecord]
    oauth_states: dict[bytes, OAuthStateRecord]
    vaults: dict[uuid.UUID, VaultRecord]
    groups: dict[uuid.UUID, GroupRecord]
    memberships: dict[uuid.UUID, MembershipRecord]
    grants: dict[uuid.UUID, GrantRecord]
    versions: dict[uuid.UUID, VersionRecord]
    compile_jobs: dict[uuid.UUID, CompileJobRecord]
    audit_events: list[AuditRecord]

    def transaction(self) -> AbstractAsyncContextManager[object]: ...

    def user_by_login(self, login: str) -> UserRecord | None: ...

    def user_by_github_id(self, github_id: int) -> UserRecord | None: ...

    def group_by_slug(self, slug: str) -> GroupRecord | None: ...

    def membership_for(
        self, group_id: uuid.UUID, user_id: uuid.UUID
    ) -> MembershipRecord | None: ...

    def grant_for(self, group_id: uuid.UUID, vault_id: uuid.UUID) -> GrantRecord | None: ...

    def active_grants(self, group_id: uuid.UUID) -> list[GrantRecord]: ...

    def denied_vault_ids(self, group_id: uuid.UUID) -> set[uuid.UUID]: ...

    def eligible_grants(self, group_id: uuid.UUID) -> list[GrantRecord]: ...

    def active_membership(self, group_id: uuid.UUID, user_id: uuid.UUID) -> bool: ...

    def utcnow(self) -> datetime: ...


class AccessRepositoryQueries:
    """Shared deterministic lookup semantics for in-memory and SQL snapshots."""

    users: dict[uuid.UUID, UserRecord]
    vaults: dict[uuid.UUID, VaultRecord]
    groups: dict[uuid.UUID, GroupRecord]
    memberships: dict[uuid.UUID, MembershipRecord]
    grants: dict[uuid.UUID, GrantRecord]

    def user_by_login(self, login: str) -> UserRecord | None:
        return next((user for user in self.users.values() if user.login == login), None)

    def user_by_github_id(self, github_id: int) -> UserRecord | None:
        return next((user for user in self.users.values() if user.github_id == github_id), None)

    def group_by_slug(self, slug: str) -> GroupRecord | None:
        return next((group for group in self.groups.values() if group.slug == slug), None)

    def membership_for(self, group_id: uuid.UUID, user_id: uuid.UUID) -> MembershipRecord | None:
        return next(
            (
                membership
                for membership in self.memberships.values()
                if membership.group_id == group_id and membership.user_id == user_id
            ),
            None,
        )

    def grant_for(self, group_id: uuid.UUID, vault_id: uuid.UUID) -> GrantRecord | None:
        return next(
            (
                grant
                for grant in self.grants.values()
                if grant.group_id == group_id and grant.vault_id == vault_id
            ),
            None,
        )

    def active_grants(self, group_id: uuid.UUID) -> list[GrantRecord]:
        return [
            grant
            for grant in self.grants.values()
            if grant.group_id == group_id and grant.state is GrantState.ACTIVE
        ]

    def denied_vault_ids(self, group_id: uuid.UUID) -> set[uuid.UUID]:
        denied_states = {GrantState.PAUSED, GrantState.REVOKED}
        return {
            grant.vault_id
            for grant in self.grants.values()
            if grant.group_id == group_id and grant.state in denied_states
        }

    def eligible_grants(self, group_id: uuid.UUID) -> list[GrantRecord]:
        return self.active_grants(group_id)

    def active_membership(self, group_id: uuid.UUID, user_id: uuid.UUID) -> bool:
        membership = self.membership_for(group_id, user_id)
        return membership is not None and membership.state is MembershipState.ACTIVE

    def utcnow(self) -> datetime:
        return datetime.now(UTC)


class InMemoryAccessRepository(AccessRepositoryQueries):
    """Deterministic transaction boundary used by the API and unit tests.

    The domain service only mutates records while holding ``transaction``. A SQL
    repository can implement the same boundary with a database transaction and
    row-level lock without changing route or policy code.
    """

    def __init__(self) -> None:
        self.users: dict[uuid.UUID, UserRecord] = {}
        self.sessions: dict[uuid.UUID, SessionRecord] = {}
        self.personal_tokens: dict[uuid.UUID, PersonalTokenRecord] = {}
        self.oauth_states: dict[bytes, OAuthStateRecord] = {}
        self.vaults: dict[uuid.UUID, VaultRecord] = {}
        self.groups: dict[uuid.UUID, GroupRecord] = {}
        self.memberships: dict[uuid.UUID, MembershipRecord] = {}
        self.grants: dict[uuid.UUID, GrantRecord] = {}
        self.versions: dict[uuid.UUID, VersionRecord] = {}
        self.compile_jobs: dict[uuid.UUID, CompileJobRecord] = {}
        self.audit_events: list[AuditRecord] = []
        self._lock = asyncio.Lock()

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[InMemoryAccessRepository]:
        async with self._lock:
            snapshot = (
                copy.deepcopy(self.users),
                copy.deepcopy(self.sessions),
                copy.deepcopy(self.personal_tokens),
                copy.deepcopy(self.oauth_states),
                copy.deepcopy(self.vaults),
                copy.deepcopy(self.groups),
                copy.deepcopy(self.memberships),
                copy.deepcopy(self.grants),
                copy.deepcopy(self.versions),
                copy.deepcopy(self.compile_jobs),
                copy.deepcopy(self.audit_events),
            )
            try:
                yield self
            except Exception:
                (
                    self.users,
                    self.sessions,
                    self.personal_tokens,
                    self.oauth_states,
                    self.vaults,
                    self.groups,
                    self.memberships,
                    self.grants,
                    self.versions,
                    self.compile_jobs,
                    self.audit_events,
                ) = snapshot
                raise
