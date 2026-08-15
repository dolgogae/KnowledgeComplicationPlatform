from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import CompileState, GrantState, SyncSessionState
from app.db.models import (
    CompileJob,
    ContributionGrant,
    GroupBrain,
    GroupBrainVersion,
    PersonalBrain,
    SyncSession,
    VaultFileRevision,
    VaultRevision,
    VaultSource,
)
from app.schemas.common import ErrorCode
from app.vault_sync.domain import (
    CommitRecord,
    ManifestFile,
    RevisionRecord,
    SyncSessionDraft,
    SyncSessionRecord,
    VaultRecord,
)
from app.vault_sync.errors import VaultSyncError, not_found
from app.vault_sync.manifest import diff_manifests


class SqlAlchemyVaultRepository:
    """Request-scoped repository; the dependency owns the surrounding transaction."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_vault(
        self,
        owner_id: uuid.UUID,
        alias: str,
        *,
        vault_id: uuid.UUID,
        personal_brain_id: uuid.UUID,
        now: datetime,
    ) -> VaultRecord:
        brain = await self.session.scalar(
            select(PersonalBrain).where(PersonalBrain.owner_id == owner_id).with_for_update()
        )
        if brain is None:
            brain = PersonalBrain(id=personal_brain_id, owner_id=owner_id, created_at=now)
            self.session.add(brain)
            await self.session.flush()
        duplicate = await self.session.scalar(
            select(VaultSource.id).where(
                VaultSource.personal_brain_id == brain.id,
                VaultSource.alias == alias,
            )
        )
        if duplicate is not None:
            raise VaultSyncError(
                ErrorCode.STATE_CONFLICT,
                "A Vault with this alias already exists.",
                status_code=409,
            )
        vault = VaultSource(
            id=vault_id,
            personal_brain_id=brain.id,
            alias=alias,
            head_revision_id=None,
            created_at=now,
        )
        self.session.add(vault)
        await self.session.flush()
        return self._vault_record(vault, owner_id)

    async def get_vault(self, owner_id: uuid.UUID, vault_id: uuid.UUID) -> VaultRecord:
        row = (
            await self.session.execute(
                select(VaultSource, PersonalBrain.owner_id)
                .join(PersonalBrain, PersonalBrain.id == VaultSource.personal_brain_id)
                .where(VaultSource.id == vault_id, PersonalBrain.owner_id == owner_id)
            )
        ).one_or_none()
        if row is None:
            raise not_found("Vault")
        return self._vault_record(row[0], row[1])

    async def get_head(
        self, owner_id: uuid.UUID, vault_id: uuid.UUID
    ) -> RevisionRecord | None:
        vault = await self.get_vault(owner_id, vault_id)
        if vault.head_revision_id is None:
            return None
        return await self._load_revision(vault.head_revision_id)

    async def open_sync_session(
        self, owner_id: uuid.UUID, draft: SyncSessionDraft
    ) -> tuple[SyncSessionRecord, bool]:
        vault = await self._lock_owned_vault(owner_id, draft.vault_id)
        existing = await self.session.scalar(
            select(SyncSession).where(
                SyncSession.vault_source_id == vault.id,
                SyncSession.idempotency_key == draft.idempotency_key,
            )
        )
        if existing is not None:
            if existing.payload_sha256 != draft.payload_sha256:
                raise VaultSyncError(
                    ErrorCode.IDEMPOTENCY_CONFLICT,
                    "The idempotency key was already used with a different payload.",
                    status_code=409,
                )
            return await self._session_record(existing), True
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
        model = SyncSession(
            id=draft.id,
            vault_source_id=draft.vault_id,
            base_revision_id=draft.base_revision_id,
            committed_revision_id=None,
            idempotency_key=draft.idempotency_key,
            payload_sha256=draft.payload_sha256,
            manifest_sha256=draft.manifest_sha256,
            manifest=[
                {"path": file.path, "sha256": file.sha256, "size": file.size}
                for file in draft.files
            ],
            required_hashes=list(draft.required_hashes),
            total_bytes=draft.total_bytes,
            state=SyncSessionState.OPEN,
            expires_at=draft.expires_at,
            committed_at=None,
            created_at=draft.created_at,
        )
        self.session.add(model)
        await self.session.flush()
        return await self._session_record(model), False

    async def get_sync_session(
        self, owner_id: uuid.UUID, session_id: uuid.UUID
    ) -> SyncSessionRecord:
        model = await self.session.scalar(
            select(SyncSession)
            .join(VaultSource, VaultSource.id == SyncSession.vault_source_id)
            .join(PersonalBrain, PersonalBrain.id == VaultSource.personal_brain_id)
            .where(SyncSession.id == session_id, PersonalBrain.owner_id == owner_id)
        )
        if model is None:
            raise not_found("Sync session")
        return await self._session_record(model)

    async def commit_sync_session(
        self,
        owner_id: uuid.UUID,
        session_id: uuid.UUID,
        *,
        revision_id: uuid.UUID,
        file_ids: tuple[uuid.UUID, ...],
        now: datetime,
    ) -> CommitRecord:
        model = await self.session.scalar(
            select(SyncSession)
            .join(VaultSource, VaultSource.id == SyncSession.vault_source_id)
            .join(PersonalBrain, PersonalBrain.id == VaultSource.personal_brain_id)
            .where(SyncSession.id == session_id, PersonalBrain.owner_id == owner_id)
            .with_for_update(of=SyncSession)
        )
        if model is None:
            raise not_found("Sync session")
        if model.state is SyncSessionState.COMMITTED:
            if model.committed_revision_id is None:
                raise RuntimeError("committed session has no revision")
            revision = await self._load_revision(model.committed_revision_id)
            return CommitRecord(
                model.committed_revision_id != model.base_revision_id,
                revision,
                False,
            )
        if model.state is not SyncSessionState.OPEN or now >= model.expires_at:
            raise VaultSyncError(
                ErrorCode.SESSION_CLOSED,
                "The sync session is closed or expired.",
                status_code=409,
            )

        vault = await self._lock_owned_vault(owner_id, model.vault_source_id)
        if vault.head_revision_id != model.base_revision_id:
            raise VaultSyncError(
                ErrorCode.REBASE_REQUIRED,
                "Vault HEAD changed before commit; start a new sync session.",
                status_code=409,
            )
        files = self._manifest_files(model.manifest)
        existing = await self.session.scalar(
            select(VaultRevision).where(
                VaultRevision.vault_source_id == vault.id,
                VaultRevision.manifest_sha256 == model.manifest_sha256,
            )
        )
        if existing is None:
            if len(file_ids) != len(files):
                raise RuntimeError("one file id is required for every manifest entry")
            revision_model = VaultRevision(
                id=revision_id,
                vault_source_id=vault.id,
                parent_revision_id=vault.head_revision_id,
                manifest_sha256=model.manifest_sha256,
                file_count=len(files),
                total_bytes=model.total_bytes,
                created_at=now,
            )
            self.session.add(revision_model)
            self.session.add_all(
                [
                    VaultFileRevision(
                        id=file_id,
                        vault_revision_id=revision_model.id,
                        path=file.path,
                        content_sha256=file.sha256,
                        size_bytes=file.size,
                        object_key=f"{file.sha256[:2]}/{file.sha256}",
                    )
                    for file_id, file in zip(file_ids, files, strict=True)
                ]
            )
            await self.session.flush()
            revision = RevisionRecord(
                revision_model.id,
                revision_model.vault_source_id,
                revision_model.parent_revision_id,
                revision_model.manifest_sha256,
                files,
                revision_model.total_bytes,
                now,
            )
            created = True
        else:
            revision = await self._load_revision(existing.id)
            created = False

        head_changed = vault.head_revision_id != revision.id
        vault.head_revision_id = revision.id
        model.committed_revision_id = revision.id
        model.state = SyncSessionState.COMMITTED
        model.committed_at = now
        await self.session.flush()
        compile_queued = (
            await self._enqueue_debounced_compiles(vault.id, revision.id, now)
            if head_changed
            else False
        )
        return CommitRecord(created, revision, compile_queued)

    async def _lock_owned_vault(
        self, owner_id: uuid.UUID, vault_id: uuid.UUID
    ) -> VaultSource:
        vault = await self.session.scalar(
            select(VaultSource)
            .join(PersonalBrain, PersonalBrain.id == VaultSource.personal_brain_id)
            .where(VaultSource.id == vault_id, PersonalBrain.owner_id == owner_id)
            .with_for_update(of=VaultSource)
        )
        if vault is None:
            raise not_found("Vault")
        return vault

    async def _load_revision(self, revision_id: uuid.UUID) -> RevisionRecord:
        revision = await self.session.get(VaultRevision, revision_id)
        if revision is None:
            raise RuntimeError("Vault HEAD points to a missing revision")
        files = tuple(
            self._file_model_record(file)
            for file in (
                await self.session.scalars(
                    select(VaultFileRevision)
                    .where(VaultFileRevision.vault_revision_id == revision.id)
                    .order_by(VaultFileRevision.path)
                )
            ).all()
        )
        return RevisionRecord(
            revision.id,
            revision.vault_source_id,
            revision.parent_revision_id,
            revision.manifest_sha256,
            files,
            revision.total_bytes,
            revision.created_at,
        )

    async def _session_record(self, model: SyncSession) -> SyncSessionRecord:
        files = self._manifest_files(model.manifest)
        previous = (
            ()
            if model.base_revision_id is None
            else (await self._load_revision(model.base_revision_id)).files
        )
        return SyncSessionRecord(
            id=model.id,
            vault_id=model.vault_source_id,
            base_revision_id=model.base_revision_id,
            committed_revision_id=model.committed_revision_id,
            idempotency_key=model.idempotency_key,
            payload_sha256=model.payload_sha256,
            manifest_sha256=model.manifest_sha256,
            files=files,
            required_hashes=tuple(model.required_hashes),
            delta=diff_manifests(previous, files),
            total_bytes=model.total_bytes,
            state=model.state,
            created_at=model.created_at,
            expires_at=model.expires_at,
            committed_at=model.committed_at,
        )

    async def _enqueue_debounced_compiles(
        self, vault_id: uuid.UUID, revision_id: uuid.UUID, now: datetime
    ) -> bool:
        group_ids = tuple(
            sorted(
                (
                    await self.session.scalars(
                        select(ContributionGrant.group_brain_id)
                        .where(
                            ContributionGrant.vault_source_id == vault_id,
                            ContributionGrant.state == GrantState.ACTIVE,
                        )
                        .distinct()
                    )
                ).all(),
                key=str,
            )
        )
        for group_id in group_ids:
            group = await self.session.scalar(
                select(GroupBrain).where(GroupBrain.id == group_id).with_for_update()
            )
            if group is None:
                continue
            input_checksum = await self._group_input_checksum(group)
            queued_job = await self.session.scalar(
                select(CompileJob)
                .where(
                    CompileJob.group_brain_id == group.id,
                    CompileJob.state == CompileState.QUEUED,
                )
                .order_by(CompileJob.available_at.desc())
                .limit(1)
                .with_for_update()
            )
            if queued_job is not None:
                version = await self.session.get(GroupBrainVersion, queued_job.group_version_id)
                if version is None:
                    raise RuntimeError("compile job points to a missing group version")
                version.input_checksum = input_checksum
                queued_job.source_revision_id = revision_id
                queued_job.available_at = now + timedelta(seconds=30)
                continue
            sequence = (
                await self.session.scalar(
                    select(func.coalesce(func.max(GroupBrainVersion.sequence), 0)).where(
                        GroupBrainVersion.group_brain_id == group.id
                    )
                )
                or 0
            ) + 1
            version = GroupBrainVersion(
                id=uuid.uuid4(),
                group_brain_id=group.id,
                sequence=sequence,
                state=CompileState.QUEUED,
                policy_epoch=group.policy_epoch,
                input_checksum=input_checksum,
                model_ids={
                    "llm": "gpt-5.6-luna",
                    "embedding": "text-embedding-3-small",
                },
                prompt_version="claims-v1",
                chunker_version="markdown-600-900-v1",
                scoring_version="rrf60-rerank-v1",
                degraded_engines=[],
                created_at=now,
            )
            self.session.add(version)
            await self.session.flush()
            self.session.add(
                CompileJob(
                    id=uuid.uuid4(),
                    group_brain_id=group.id,
                    group_version_id=version.id,
                    source_revision_id=revision_id,
                    deduplication_key=f"debounce:{version.id}",
                    state=CompileState.QUEUED,
                    attempt=0,
                    available_at=now + timedelta(seconds=30),
                    created_at=now,
                )
            )
        await self.session.flush()
        return bool(group_ids)

    async def _group_input_checksum(self, group: GroupBrain) -> str:
        rows = (
            await self.session.execute(
                select(
                    ContributionGrant.id,
                    ContributionGrant.vault_source_id,
                    VaultSource.head_revision_id,
                )
                .join(VaultSource, VaultSource.id == ContributionGrant.vault_source_id)
                .where(
                    ContributionGrant.group_brain_id == group.id,
                    ContributionGrant.state == GrantState.ACTIVE,
                )
            )
        ).all()
        inputs = sorted(
            (
                {
                    "grantId": str(grant_id),
                    "vaultId": str(source_id),
                    "revisionId": str(head_id) if head_id is not None else None,
                }
                for grant_id, source_id, head_id in rows
            ),
            key=lambda item: (item["vaultId"] or "", item["grantId"] or ""),
        )
        payload = json.dumps(
            {"policyEpoch": group.policy_epoch, "inputs": inputs},
            separators=(",", ":"),
            sort_keys=True,
        ).encode()
        return hashlib.sha256(payload).hexdigest()

    @staticmethod
    def _vault_record(vault: VaultSource, owner_id: uuid.UUID) -> VaultRecord:
        return VaultRecord(
            vault.id,
            owner_id,
            vault.alias,
            vault.head_revision_id,
            vault.created_at,
        )

    @staticmethod
    def _manifest_files(manifest: list[dict[str, object]]) -> tuple[ManifestFile, ...]:
        return tuple(
            ManifestFile(
                path=str(item["path"]),
                sha256=str(item["sha256"]),
                size=int(str(item["size"])),
            )
            for item in manifest
        )

    @staticmethod
    def _file_model_record(model: VaultFileRevision) -> ManifestFile:
        return ManifestFile(model.path, model.content_sha256, model.size_bytes)
