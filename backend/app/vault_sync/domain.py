from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from app.db.enums import SyncSessionState


@dataclass(frozen=True, slots=True)
class ManifestFile:
    path: str
    sha256: str
    size: int


@dataclass(frozen=True, slots=True)
class FileDeltaRecord:
    path: str
    previous_path: str | None
    kind: str
    sha256: str | None


@dataclass(frozen=True, slots=True)
class VaultRecord:
    id: uuid.UUID
    owner_id: uuid.UUID
    alias: str
    head_revision_id: uuid.UUID | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class RevisionRecord:
    id: uuid.UUID
    vault_id: uuid.UUID
    parent_revision_id: uuid.UUID | None
    manifest_sha256: str
    files: tuple[ManifestFile, ...]
    total_bytes: int
    created_at: datetime


@dataclass(frozen=True, slots=True)
class SyncSessionDraft:
    id: uuid.UUID
    vault_id: uuid.UUID
    base_revision_id: uuid.UUID | None
    idempotency_key: str
    payload_sha256: str
    manifest_sha256: str
    files: tuple[ManifestFile, ...]
    required_hashes: tuple[str, ...]
    total_bytes: int
    created_at: datetime
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class SyncSessionRecord:
    id: uuid.UUID
    vault_id: uuid.UUID
    base_revision_id: uuid.UUID | None
    committed_revision_id: uuid.UUID | None
    idempotency_key: str
    payload_sha256: str
    manifest_sha256: str
    files: tuple[ManifestFile, ...]
    required_hashes: tuple[str, ...]
    delta: tuple[FileDeltaRecord, ...]
    total_bytes: int
    state: SyncSessionState
    created_at: datetime
    expires_at: datetime
    committed_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class CommitRecord:
    created: bool
    revision: RevisionRecord
    compile_queued: bool
