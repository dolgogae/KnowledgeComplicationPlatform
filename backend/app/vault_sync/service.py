from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from app.db.enums import SyncSessionState
from app.schemas.common import ErrorCode
from app.schemas.vault import (
    FileDelta,
    SyncCommitResult,
    SyncSessionCreate,
    SyncSessionView,
    VaultCreate,
    VaultHead,
    VaultRevisionView,
    VaultView,
)
from app.vault_sync.domain import ManifestFile, RevisionRecord, SyncSessionDraft, SyncSessionRecord
from app.vault_sync.errors import VaultSyncError
from app.vault_sync.manifest import (
    MAX_FILE_BYTES,
    MAX_REVISION_BYTES,
    manifest_sha256,
    sync_payload_sha256,
    unique_hashes,
    validate_manifest,
)
from app.vault_sync.object_store import ContentAddressedObjectStore
from app.vault_sync.repository import VaultRepository

SESSION_LIFETIME = timedelta(hours=1)


def utc_now() -> datetime:
    return datetime.now(UTC)


class VaultSyncService:
    def __init__(
        self,
        repository: VaultRepository,
        object_store: ContentAddressedObjectStore,
        *,
        clock: Callable[[], datetime] = utc_now,
        uuid_factory: Callable[[], uuid.UUID] = uuid.uuid4,
    ) -> None:
        self.repository = repository
        self.object_store = object_store
        self.clock = clock
        self.uuid_factory = uuid_factory

    async def create_vault(self, owner_id: uuid.UUID, command: VaultCreate) -> VaultView:
        alias = command.alias.strip()
        if not alias:
            raise VaultSyncError(
                ErrorCode.BAD_REQUEST,
                "Vault alias may not be blank.",
                status_code=400,
            )
        record = await self.repository.create_vault(
            owner_id,
            alias,
            vault_id=self.uuid_factory(),
            personal_brain_id=self.uuid_factory(),
            now=self.clock(),
        )
        return VaultView(
            id=record.id,
            alias=record.alias,
            head_revision_id=record.head_revision_id,
            created_at=record.created_at,
        )

    async def get_head(self, owner_id: uuid.UUID, vault_id: uuid.UUID) -> VaultHead:
        revision = await self.repository.get_head(owner_id, vault_id)
        return VaultHead(
            vault_id=vault_id,
            revision=None if revision is None else self._revision_view(revision),
        )

    async def create_sync_session(
        self,
        owner_id: uuid.UUID,
        vault_id: uuid.UUID,
        command: SyncSessionCreate,
        idempotency_key: str,
    ) -> tuple[SyncSessionView, bool]:
        if not idempotency_key or len(idempotency_key) > 200:
            raise VaultSyncError(
                ErrorCode.BAD_REQUEST,
                "Idempotency-Key must contain between 1 and 200 characters.",
                status_code=400,
            )
        files = tuple(
            ManifestFile(file.path, file.sha256, file.size) for file in command.files
        )
        try:
            total_bytes = validate_manifest(files)
        except ValueError as error:
            message = str(error)
            status_code = 413 if "exceeds" in message else 400
            code = ErrorCode.PAYLOAD_TOO_LARGE if status_code == 413 else ErrorCode.BAD_REQUEST
            raise VaultSyncError(code, message, status_code=status_code) from error
        calculated_manifest = manifest_sha256(files)
        if calculated_manifest != command.manifest_sha256:
            raise VaultSyncError(
                ErrorCode.BAD_REQUEST,
                "manifestSha256 does not match the canonical manifest payload.",
                status_code=400,
                details={
                    "expectedManifestSha256": calculated_manifest,
                    "suppliedManifestSha256": command.manifest_sha256,
                },
            )
        size_by_hash = {file.sha256: file.size for file in files}
        required_hashes = tuple(
            digest
            for digest in unique_hashes(files)
            if not self.object_store.has(digest, size_by_hash[digest])
        )
        now = self.clock()
        draft = SyncSessionDraft(
            id=self.uuid_factory(),
            vault_id=vault_id,
            base_revision_id=command.base_revision_id,
            idempotency_key=idempotency_key,
            payload_sha256=sync_payload_sha256(
                command.base_revision_id,
                command.manifest_sha256,
                files,
            ),
            manifest_sha256=command.manifest_sha256,
            files=files,
            required_hashes=required_hashes,
            total_bytes=total_bytes,
            created_at=now,
            expires_at=now + SESSION_LIFETIME,
        )
        session, replayed = await self.repository.open_sync_session(owner_id, draft)
        return self._session_view(session), replayed

    async def upload_file(
        self,
        owner_id: uuid.UUID,
        session_id: uuid.UUID,
        sha256: str,
        content: bytes,
    ) -> None:
        session = await self.repository.get_sync_session(owner_id, session_id)
        self._ensure_open(session)
        if sha256 not in session.required_hashes:
            raise VaultSyncError(
                ErrorCode.STATE_CONFLICT,
                "This content hash was not requested for the sync session.",
                status_code=409,
            )
        expected = next(file for file in session.files if file.sha256 == sha256)
        self.object_store.put_markdown(sha256, content, expected_size=expected.size)

    async def commit_sync_session(
        self,
        owner_id: uuid.UUID,
        session_id: uuid.UUID,
    ) -> SyncCommitResult:
        session = await self.repository.get_sync_session(owner_id, session_id)
        if session.state is not SyncSessionState.COMMITTED:
            self._ensure_open(session)
            missing = [
                digest
                for digest in unique_hashes(session.files)
                if not self.object_store.has(
                    digest,
                    next(file.size for file in session.files if file.sha256 == digest),
                )
            ]
            if missing:
                raise VaultSyncError(
                    ErrorCode.MISSING_UPLOADS,
                    "The sync session cannot commit until all requested content is uploaded.",
                    status_code=409,
                    details={"missingHashes": missing},
                )
        result = await self.repository.commit_sync_session(
            owner_id,
            session_id,
            revision_id=self.uuid_factory(),
            file_ids=tuple(self.uuid_factory() for _ in session.files),
            now=self.clock(),
        )
        return SyncCommitResult(
            created=result.created,
            revision=self._revision_view(result.revision),
            compile_queued=result.compile_queued,
        )

    def _ensure_open(self, session: SyncSessionRecord) -> None:
        if session.state is not SyncSessionState.OPEN or self.clock() >= session.expires_at:
            raise VaultSyncError(
                ErrorCode.SESSION_CLOSED,
                "The sync session is closed or expired.",
                status_code=409,
            )

    @staticmethod
    def _session_view(session: SyncSessionRecord) -> SyncSessionView:
        return SyncSessionView(
            id=session.id,
            vault_id=session.vault_id,
            state=session.state,
            manifest_sha256=session.manifest_sha256,
            required_hashes=list(session.required_hashes),
            delta=[
                FileDelta(
                    path=delta.path,
                    previous_path=delta.previous_path,
                    kind=delta.kind,
                    sha256=delta.sha256,
                )
                for delta in session.delta
            ],
            expires_at=session.expires_at,
        )

    @staticmethod
    def _revision_view(revision: RevisionRecord) -> VaultRevisionView:
        return VaultRevisionView(
            id=revision.id,
            vault_id=revision.vault_id,
            parent_revision_id=revision.parent_revision_id,
            manifest_sha256=revision.manifest_sha256,
            file_count=len(revision.files),
            total_bytes=revision.total_bytes,
            created_at=revision.created_at,
        )


__all__ = [
    "MAX_FILE_BYTES",
    "MAX_REVISION_BYTES",
    "VaultSyncService",
]
