from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Protocol

from app.db.enums import SyncSessionState
from app.schemas.common import ErrorCode
from app.vault_sync.domain import (
    CommitRecord,
    RevisionRecord,
    SyncSessionDraft,
    SyncSessionRecord,
    VaultRecord,
)
from app.vault_sync.errors import VaultSyncError, not_found
from app.vault_sync.manifest import diff_manifests


class VaultRepository(Protocol):
    async def create_vault(
        self,
        owner_id: uuid.UUID,
        alias: str,
        *,
        vault_id: uuid.UUID,
        personal_brain_id: uuid.UUID,
        now: datetime,
    ) -> VaultRecord: ...

    async def get_vault(self, owner_id: uuid.UUID, vault_id: uuid.UUID) -> VaultRecord: ...

    async def get_head(self, owner_id: uuid.UUID, vault_id: uuid.UUID) -> RevisionRecord | None: ...

    async def open_sync_session(
        self, owner_id: uuid.UUID, draft: SyncSessionDraft
    ) -> tuple[SyncSessionRecord, bool]: ...

    async def get_sync_session(
        self, owner_id: uuid.UUID, session_id: uuid.UUID
    ) -> SyncSessionRecord: ...

    async def commit_sync_session(
        self,
        owner_id: uuid.UUID,
        session_id: uuid.UUID,
        *,
        revision_id: uuid.UUID,
        file_ids: tuple[uuid.UUID, ...],
        now: datetime,
    ) -> CommitRecord: ...


@dataclass(frozen=True, slots=True)
class QueuedCompile:
    group_id: uuid.UUID
    source_revision_id: uuid.UUID
    available_at: datetime


class InMemoryVaultRepository:
    """Deterministic repository used by domain and HTTP contract tests."""

    def __init__(self) -> None:
        self.vaults: dict[uuid.UUID, VaultRecord] = {}
        self.revisions: dict[uuid.UUID, RevisionRecord] = {}
        self.sessions: dict[uuid.UUID, SyncSessionRecord] = {}
        self.idempotency: dict[tuple[uuid.UUID, str], uuid.UUID] = {}
        self.personal_brains: dict[uuid.UUID, uuid.UUID] = {}
        self.active_groups_by_vault: dict[uuid.UUID, set[uuid.UUID]] = {}
        self.queued_compiles: dict[uuid.UUID, QueuedCompile] = {}
        self._lock = asyncio.Lock()

    async def create_vault(
        self,
        owner_id: uuid.UUID,
        alias: str,
        *,
        vault_id: uuid.UUID,
        personal_brain_id: uuid.UUID,
        now: datetime,
    ) -> VaultRecord:
        async with self._lock:
            if any(
                vault.owner_id == owner_id and vault.alias == alias
                for vault in self.vaults.values()
            ):
                raise VaultSyncError(
                    ErrorCode.STATE_CONFLICT,
                    "A Vault with this alias already exists.",
                    status_code=409,
                )
            self.personal_brains.setdefault(owner_id, personal_brain_id)
            vault = VaultRecord(vault_id, owner_id, alias, None, now)
            self.vaults[vault.id] = vault
            return vault

    async def get_vault(self, owner_id: uuid.UUID, vault_id: uuid.UUID) -> VaultRecord:
        vault = self.vaults.get(vault_id)
        if vault is None or vault.owner_id != owner_id:
            raise not_found("Vault")
        return vault

    async def get_head(self, owner_id: uuid.UUID, vault_id: uuid.UUID) -> RevisionRecord | None:
        vault = await self.get_vault(owner_id, vault_id)
        return None if vault.head_revision_id is None else self.revisions[vault.head_revision_id]

    async def open_sync_session(
        self, owner_id: uuid.UUID, draft: SyncSessionDraft
    ) -> tuple[SyncSessionRecord, bool]:
        async with self._lock:
            vault = self._owned_vault(owner_id, draft.vault_id)
            existing_id = self.idempotency.get((vault.id, draft.idempotency_key))
            if existing_id is not None:
                existing = self.sessions[existing_id]
                if existing.payload_sha256 != draft.payload_sha256:
                    raise VaultSyncError(
                        ErrorCode.IDEMPOTENCY_CONFLICT,
                        "The idempotency key was already used with a different payload.",
                        status_code=409,
                    )
                return existing, True
            if vault.head_revision_id != draft.base_revision_id:
                raise VaultSyncError(
                    ErrorCode.REBASE_REQUIRED,
                    "Vault HEAD changed; rescan and retry from the current revision.",
                    status_code=409,
                    details={
                        "expectedBaseRevisionId": str(vault.head_revision_id)
                        if vault.head_revision_id
                        else None
                    },
                )
            previous_files = (
                ()
                if draft.base_revision_id is None
                else self.revisions[draft.base_revision_id].files
            )
            session = SyncSessionRecord(
                id=draft.id,
                vault_id=draft.vault_id,
                base_revision_id=draft.base_revision_id,
                committed_revision_id=None,
                idempotency_key=draft.idempotency_key,
                payload_sha256=draft.payload_sha256,
                manifest_sha256=draft.manifest_sha256,
                files=draft.files,
                required_hashes=draft.required_hashes,
                delta=diff_manifests(previous_files, draft.files),
                total_bytes=draft.total_bytes,
                state=SyncSessionState.OPEN,
                created_at=draft.created_at,
                expires_at=draft.expires_at,
            )
            self.sessions[session.id] = session
            self.idempotency[(vault.id, session.idempotency_key)] = session.id
            return session, False

    async def get_sync_session(
        self, owner_id: uuid.UUID, session_id: uuid.UUID
    ) -> SyncSessionRecord:
        session = self.sessions.get(session_id)
        if session is None:
            raise not_found("Sync session")
        self._owned_vault(owner_id, session.vault_id)
        return session

    async def commit_sync_session(
        self,
        owner_id: uuid.UUID,
        session_id: uuid.UUID,
        *,
        revision_id: uuid.UUID,
        file_ids: tuple[uuid.UUID, ...],
        now: datetime,
    ) -> CommitRecord:
        del file_ids  # File row identifiers matter only to the SQL repository.
        async with self._lock:
            session = self.sessions.get(session_id)
            if session is None:
                raise not_found("Sync session")
            vault = self._owned_vault(owner_id, session.vault_id)
            if session.state is SyncSessionState.COMMITTED:
                if session.committed_revision_id is None:
                    raise RuntimeError("committed session has no revision")
                revision = self.revisions[session.committed_revision_id]
                return CommitRecord(
                    session.committed_revision_id != session.base_revision_id,
                    revision,
                    False,
                )
            if session.state is not SyncSessionState.OPEN or now >= session.expires_at:
                raise VaultSyncError(
                    ErrorCode.SESSION_CLOSED,
                    "The sync session is closed or expired.",
                    status_code=409,
                )
            if vault.head_revision_id != session.base_revision_id:
                raise VaultSyncError(
                    ErrorCode.REBASE_REQUIRED,
                    "Vault HEAD changed before commit; start a new sync session.",
                    status_code=409,
                )

            existing = next(
                (
                    revision
                    for revision in self.revisions.values()
                    if revision.vault_id == vault.id
                    and revision.manifest_sha256 == session.manifest_sha256
                ),
                None,
            )
            if existing is None:
                revision = RevisionRecord(
                    id=revision_id,
                    vault_id=vault.id,
                    parent_revision_id=vault.head_revision_id,
                    manifest_sha256=session.manifest_sha256,
                    files=session.files,
                    total_bytes=session.total_bytes,
                    created_at=now,
                )
                self.revisions[revision.id] = revision
                created = True
            else:
                revision = existing
                created = False

            head_changed = vault.head_revision_id != revision.id
            self.vaults[vault.id] = replace(vault, head_revision_id=revision.id)
            self.sessions[session.id] = replace(
                session,
                committed_revision_id=revision.id,
                state=SyncSessionState.COMMITTED,
                committed_at=now,
            )
            compile_queued = (
                self._enqueue_compiles(vault.id, revision.id, now) if head_changed else False
            )
            return CommitRecord(created, revision, compile_queued)

    def activate_grant(self, vault_id: uuid.UUID, group_id: uuid.UUID) -> None:
        self.active_groups_by_vault.setdefault(vault_id, set()).add(group_id)

    def deactivate_grant(self, vault_id: uuid.UUID, group_id: uuid.UUID) -> None:
        groups = self.active_groups_by_vault.get(vault_id)
        if groups is None:
            return
        groups.discard(group_id)
        if not groups:
            self.active_groups_by_vault.pop(vault_id, None)

    def _owned_vault(self, owner_id: uuid.UUID, vault_id: uuid.UUID) -> VaultRecord:
        vault = self.vaults.get(vault_id)
        if vault is None or vault.owner_id != owner_id:
            raise not_found("Vault")
        return vault

    def _enqueue_compiles(self, vault_id: uuid.UUID, revision_id: uuid.UUID, now: datetime) -> bool:
        groups = self.active_groups_by_vault.get(vault_id, set())
        for group_id in groups:
            self.queued_compiles[group_id] = QueuedCompile(
                group_id,
                revision_id,
                now + timedelta(seconds=30),
            )
        return bool(groups)
