from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import shutil
import tempfile
import uuid
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any, cast

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.access.sqlalchemy_repository import group_advisory_key
from app.compiler.domain import CompiledArtifact, CompileInput, GrantSnapshot, VaultMarkdownFile
from app.compiler.pipeline import KnowledgeCompiler
from app.compiler.validation import validate_artifact
from app.config import Settings
from app.db.enums import CompileState, EvidenceStance, GrantState
from app.db.models import (
    Chunk,
    Claim,
    CompileJob,
    ConflictClaim,
    ConflictSet,
    ContributionGrant,
    Document,
    Entity,
    Evidence,
    GroupBrain,
    GroupBrainVersion,
    KnowledgeGraphEdge,
    VaultFileRevision,
    VaultRevision,
    VaultSource,
)
from app.mcp.runtime import ALL_MCP_ENGINES, create_mcp_kernel
from app.mcp.sqlalchemy_records import TransactionalEngineArtifactRepository
from app.vault_sync.object_store import ContentAddressedObjectStore

LOGGER = logging.getLogger("group-brain-worker")


def signed_uuid_advisory_key(value: uuid.UUID) -> int:
    """Compatibility alias for the canonical Group advisory key."""

    return group_advisory_key(value)


class SqlCompileWorker:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        object_store: ContentAddressedObjectStore,
        compiler: KnowledgeCompiler,
        settings: Settings,
        *,
        worker_id: str | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.object_store = object_store
        self.compiler = compiler
        self.settings = settings
        self.worker_id = worker_id or f"worker-{uuid.uuid4()}"

    async def run(self, stopped: asyncio.Event) -> None:
        while not stopped.is_set():
            claimed = await self.claim_next()
            if claimed is None:
                try:
                    await asyncio.wait_for(stopped.wait(), self.settings.worker_poll_seconds)
                except TimeoutError:
                    continue
                continue
            job_id, _ = claimed
            await self.process(job_id)

    async def claim_next(self) -> tuple[uuid.UUID, uuid.UUID] | None:
        """Atomically claim one due job without blocking another dispatcher."""

        async with self.session_factory() as session, session.begin():
            await self._expire_stale_leases(session)
            candidate = (
                await session.execute(
                    select(CompileJob.id, CompileJob.group_brain_id)
                    .join(GroupBrainVersion, GroupBrainVersion.id == CompileJob.group_version_id)
                    .where(
                        CompileJob.state == CompileState.QUEUED,
                        CompileJob.available_at <= func.now(),
                        GroupBrainVersion.state == CompileState.QUEUED,
                    )
                    .order_by(CompileJob.available_at, CompileJob.created_at, CompileJob.id)
                    .limit(1)
                )
            ).one_or_none()
            if candidate is None:
                return None
            job_id, group_id = candidate
            await session.execute(
                text("SELECT pg_advisory_xact_lock(:key)"),
                {"key": group_advisory_key(group_id)},
            )
            job = await session.scalar(
                select(CompileJob)
                .join(GroupBrainVersion, GroupBrainVersion.id == CompileJob.group_version_id)
                .where(
                    CompileJob.id == job_id,
                    CompileJob.state == CompileState.QUEUED,
                    CompileJob.available_at <= func.now(),
                    GroupBrainVersion.state == CompileState.QUEUED,
                )
                .with_for_update(skip_locked=True, of=CompileJob)
            )
            if job is None:
                return None
            version = await session.scalar(
                select(GroupBrainVersion)
                .where(GroupBrainVersion.id == job.group_version_id)
                .with_for_update()
            )
            if version is None:
                raise RuntimeError("compile job points to a missing version")
            job.state = CompileState.BUILDING
            job.attempt += 1
            job.locked_by = self.worker_id
            job.locked_at = datetime.now(UTC)
            version.state = CompileState.BUILDING
            await session.flush()
            return job.id, job.group_brain_id

    async def _expire_stale_leases(self, session: AsyncSession) -> None:
        threshold = datetime.now(UTC) - timedelta(seconds=self.settings.worker_stale_seconds)
        stale = (
            await session.execute(
                select(CompileJob.id, CompileJob.group_brain_id)
                .where(
                    CompileJob.state.in_((CompileState.BUILDING, CompileState.VALIDATING)),
                    CompileJob.locked_at < threshold,
                )
                .order_by(CompileJob.group_brain_id, CompileJob.id)
            )
        ).all()
        for job_id, group_id in stale:
            await session.execute(
                text("SELECT pg_advisory_xact_lock(:key)"),
                {"key": group_advisory_key(group_id)},
            )
            job = await session.scalar(
                select(CompileJob)
                .where(
                    CompileJob.id == job_id,
                    CompileJob.state.in_((CompileState.BUILDING, CompileState.VALIDATING)),
                    CompileJob.locked_at < threshold,
                )
                .with_for_update(skip_locked=True)
            )
            if job is None:
                continue
            version = await session.scalar(
                select(GroupBrainVersion)
                .where(GroupBrainVersion.id == job.group_version_id)
                .with_for_update()
            )
            job.state = CompileState.FAILED
            job.completed_at = datetime.now(UTC)
            if version is not None and version.state in {
                CompileState.BUILDING,
                CompileState.VALIDATING,
            }:
                version.state = CompileState.FAILED
                version.failure_code = "WORKER_LEASE_EXPIRED"
                version.failure_detail = (
                    f"worker {job.locked_by or 'unknown'} did not finish within "
                    f"{self.settings.worker_stale_seconds}s"
                )

    async def process(self, job_id: uuid.UUID) -> None:
        heartbeat_stop = asyncio.Event()
        heartbeat = asyncio.create_task(self._heartbeat(job_id, heartbeat_stop))
        try:
            await self._process(job_id)
        except Exception as exc:
            LOGGER.exception("compile_job_failed", extra={"job_id": str(job_id)})
            await self._fail(job_id, exc)
        finally:
            heartbeat_stop.set()
            await heartbeat

    async def _heartbeat(self, job_id: uuid.UUID, stopped: asyncio.Event) -> None:
        interval = min(30.0, self.settings.worker_stale_seconds / 3)
        while not stopped.is_set():
            try:
                await asyncio.wait_for(stopped.wait(), interval)
                return
            except TimeoutError:
                pass
            try:
                async with self.session_factory() as session, session.begin():
                    await session.execute(
                        update(CompileJob)
                        .where(
                            CompileJob.id == job_id,
                            CompileJob.state == CompileState.BUILDING,
                            CompileJob.locked_by == self.worker_id,
                        )
                        .values(locked_at=datetime.now(UTC))
                    )
            except Exception:
                LOGGER.warning(
                    "compile_job_heartbeat_failed",
                    extra={"job_id": str(job_id)},
                    exc_info=True,
                )

    async def _process(self, job_id: uuid.UUID) -> None:
        snapshot = await self._snapshot(job_id)
        if snapshot is None:
            return
        source, version_id = snapshot
        artifact = await asyncio.to_thread(self.compiler.compile, version_id, source)
        validate_artifact(artifact, source)
        artifact_repository = TransactionalEngineArtifactRepository(self.session_factory)
        try:
            frozen_vault = self._materialize_frozen_vault(version_id, source, artifact)
            kernel = create_mcp_kernel(self.settings, artifact_repository)
            try:
                mcp = await kernel.build_all(version_id, frozen_vault)
            finally:
                await kernel.close()
            degraded = mcp.degraded_engines
        except Exception as exc:
            detail = f"{type(exc).__name__}: {exc}"
            for engine in ALL_MCP_ENGINES:
                await artifact_repository.ensure_failed(version_id, engine, detail)
            degraded = ALL_MCP_ENGINES
        artifact = replace(artifact, degraded_engines=degraded)
        validate_artifact(artifact, source)
        await self._validate_persist_activate(job_id, source, artifact)

    async def _snapshot(self, job_id: uuid.UUID) -> tuple[CompileInput, uuid.UUID] | None:
        async with self.session_factory() as session, session.begin():
            job = await session.get(CompileJob, job_id)
            if job is None:
                return None
            await session.execute(
                text("SELECT pg_advisory_xact_lock(:key)"),
                {"key": group_advisory_key(job.group_brain_id)},
            )
            job = await session.scalar(
                select(CompileJob).where(CompileJob.id == job_id).with_for_update()
            )
            if job is None or job.state is not CompileState.BUILDING:
                return None
            version = await session.scalar(
                select(GroupBrainVersion)
                .where(GroupBrainVersion.id == job.group_version_id)
                .with_for_update()
            )
            group = await session.scalar(
                select(GroupBrain).where(GroupBrain.id == job.group_brain_id).with_for_update()
            )
            if version is None or group is None:
                raise RuntimeError("compile job has missing Group state")
            if version.state is not CompileState.BUILDING:
                return None

            source = await self._freeze_input(session, group, version.created_at)
            if version.policy_epoch != source.policy_epoch:
                version.state = CompileState.SUPERSEDED
                job.state = CompileState.SUPERSEDED
                job.completed_at = datetime.now(UTC)
                return None
            duplicate = await session.scalar(
                select(GroupBrainVersion.id).where(
                    GroupBrainVersion.group_brain_id == group.id,
                    GroupBrainVersion.input_checksum == source.input_checksum,
                    GroupBrainVersion.id != version.id,
                    GroupBrainVersion.state.in_((CompileState.READY, CompileState.READY_DEGRADED)),
                )
            )
            if duplicate is not None:
                version.state = CompileState.SUPERSEDED
                job.state = CompileState.SUPERSEDED
                job.completed_at = datetime.now(UTC)
                return None

            version.input_checksum = source.input_checksum
            version.model_ids = dict(source.model_ids)
            version.prompt_version = source.prompt_version
            version.chunker_version = source.chunker_version
            version.scoring_version = source.scoring_version
            await session.flush()
            return source, version.id

    async def _validate_persist_activate(
        self,
        job_id: uuid.UUID,
        source: CompileInput,
        artifact: CompiledArtifact,
    ) -> None:
        async with self.session_factory() as session, session.begin():
            job = await session.get(CompileJob, job_id)
            if job is None:
                return
            await session.execute(
                text("SELECT pg_advisory_xact_lock(:key)"),
                {"key": group_advisory_key(job.group_brain_id)},
            )
            job = await session.scalar(
                select(CompileJob).where(CompileJob.id == job_id).with_for_update()
            )
            version = await session.scalar(
                select(GroupBrainVersion)
                .where(GroupBrainVersion.id == artifact.version_id)
                .with_for_update()
            )
            group = await session.scalar(
                select(GroupBrain).where(GroupBrain.id == source.group_id).with_for_update()
            )
            if job is None or version is None or group is None:
                raise RuntimeError("compile state disappeared before validation")
            if job.state is not CompileState.BUILDING or version.state is not CompileState.BUILDING:
                return

            current = await self._freeze_input(session, group, source.compiled_at)
            if current.input_checksum != source.input_checksum:
                version.state = CompileState.SUPERSEDED
                job.state = CompileState.SUPERSEDED
                job.completed_at = datetime.now(UTC)
                return
            duplicate = await session.scalar(
                select(GroupBrainVersion.id).where(
                    GroupBrainVersion.group_brain_id == group.id,
                    GroupBrainVersion.id != version.id,
                    GroupBrainVersion.input_checksum == source.input_checksum,
                    (GroupBrainVersion.sequence < version.sequence)
                    | GroupBrainVersion.state.in_(
                        (CompileState.READY, CompileState.READY_DEGRADED)
                    ),
                )
            )
            if duplicate is not None:
                version.state = CompileState.SUPERSEDED
                job.state = CompileState.SUPERSEDED
                job.completed_at = datetime.now(UTC)
                return

            version.state = CompileState.VALIDATING
            job.state = CompileState.VALIDATING
            await self._persist_artifact(session, version.id, artifact)

            ready_state = (
                CompileState.READY_DEGRADED if artifact.degraded_engines else CompileState.READY
            )
            version.artifact_checksum = artifact.artifact_checksum
            version.health_score = artifact.health.score
            version.health = self._json(asdict(artifact.health))
            version.knowledge_dna = self._json(asdict(artifact.knowledge_dna))
            version.degraded_engines = list(artifact.degraded_engines)
            version.ready_at = datetime.now(UTC)
            version.state = ready_state
            job.state = ready_state
            job.completed_at = version.ready_at
            group.live_version_id = version.id
            await session.flush()

    async def _freeze_input(
        self,
        session: AsyncSession,
        group: GroupBrain,
        compiled_at: datetime,
    ) -> CompileInput:
        rows = (
            await session.execute(
                select(ContributionGrant, VaultSource, VaultRevision)
                .join(VaultSource, VaultSource.id == ContributionGrant.vault_source_id)
                .join(VaultRevision, VaultRevision.id == VaultSource.head_revision_id)
                .where(
                    ContributionGrant.group_brain_id == group.id,
                    ContributionGrant.state == GrantState.ACTIVE,
                )
                .order_by(ContributionGrant.id)
                .with_for_update(of=(ContributionGrant, VaultSource, VaultRevision))
            )
        ).all()
        grants: list[GrantSnapshot] = []
        for grant, vault, revision in rows:
            file_rows = (
                await session.scalars(
                    select(VaultFileRevision)
                    .where(VaultFileRevision.vault_revision_id == revision.id)
                    .order_by(VaultFileRevision.path)
                    .with_for_update()
                )
            ).all()
            files: list[VaultMarkdownFile] = []
            for file in file_rows:
                object_path = self.object_store.path_for(file.content_sha256)
                content_bytes = object_path.read_bytes()
                if len(content_bytes) != file.size_bytes:
                    raise RuntimeError(f"CAS object size mismatch for {file.path}")
                files.append(
                    VaultMarkdownFile(
                        file_revision_id=file.id,
                        path=file.path,
                        content=content_bytes.decode("utf-8", errors="strict"),
                        content_sha256=file.content_sha256,
                    )
                )
            grants.append(
                GrantSnapshot(
                    grant_id=grant.id,
                    vault_source_id=vault.id,
                    vault_alias=vault.alias,
                    state=grant.state.value,
                    revision_id=revision.id,
                    revision_at=revision.created_at,
                    files=tuple(files),
                    reliability=0.8,
                )
            )
        return CompileInput(
            group_id=group.id,
            policy_epoch=group.policy_epoch,
            compiled_at=compiled_at,
            grants=tuple(grants),
            model_ids=self.compiler.model_ids,
            prompt_version=self.compiler.extraction_provider.prompt_version,
        )

    async def _persist_artifact(
        self,
        session: AsyncSession,
        version_id: uuid.UUID,
        artifact: CompiledArtifact,
    ) -> None:
        if any(len(chunk.embedding) != 1_536 for chunk in artifact.chunks):
            raise RuntimeError("compiled embeddings must match vector(1536)")
        session.add_all(
            [
                Document(
                    id=item.id,
                    group_version_id=version_id,
                    contribution_grant_id=item.grant_id,
                    vault_revision_id=item.revision_id,
                    vault_file_revision_id=item.file_revision_id,
                    source_cluster_id=item.source_cluster_id,
                    path=item.path,
                    title=item.title,
                    content_sha256=item.content_sha256,
                )
                for item in artifact.documents
            ]
        )
        session.add_all(
            [
                Entity(
                    id=item.id,
                    group_version_id=version_id,
                    canonical_key=item.canonical_key,
                    name=item.name,
                    entity_type=item.entity_type,
                    attributes={},
                )
                for item in artifact.entities
            ]
        )
        await session.flush()
        session.add_all(
            [
                Chunk(
                    id=item.id,
                    document_id=item.document_id,
                    ordinal=item.ordinal,
                    heading=item.heading,
                    line_start=item.line_start,
                    line_end=item.line_end,
                    token_count=item.token_count,
                    content=item.content,
                    content_sha256=item.content_sha256,
                    search_tsv=func.to_tsvector("simple", item.content),
                    embedding=list(item.embedding),
                )
                for item in artifact.chunks
            ]
        )
        session.add_all(
            [
                Claim(
                    id=item.id,
                    group_version_id=version_id,
                    subject_entity_id=item.subject_entity_id,
                    canonical_key=item.canonical_key,
                    subject_text=item.subject_text,
                    predicate=item.predicate,
                    object_text=item.object_text,
                    normalized_object=item.normalized_object,
                    alpha=item.alpha,
                    beta=item.beta,
                    confidence=item.confidence,
                )
                for item in artifact.claims
            ]
        )
        await session.flush()
        session.add_all(
            [
                Evidence(
                    id=item.id,
                    claim_id=item.claim_id,
                    chunk_id=item.chunk_id,
                    stance=EvidenceStance(item.stance.value),
                    quote=item.quote,
                    quote_sha256=item.quote_sha256,
                    vault_revision_id=item.vault_revision_id,
                    path=item.path,
                    heading=item.heading,
                    line_start=item.line_start,
                    line_end=item.line_end,
                    reliability=item.reliability,
                    entailment=item.entailment,
                    freshness=item.freshness,
                    independence=item.independence,
                )
                for item in artifact.evidence
            ]
        )
        session.add_all(
            [
                ConflictSet(
                    id=item.id,
                    group_version_id=version_id,
                    subject_text=item.subject_text,
                    predicate=item.predicate,
                )
                for item in artifact.conflict_sets
            ]
        )
        await session.flush()
        session.add_all(
            [
                ConflictClaim(conflict_set_id=conflict.id, claim_id=claim_id)
                for conflict in artifact.conflict_sets
                for claim_id in conflict.claim_ids
            ]
        )
        session.add_all(
            [
                KnowledgeGraphEdge(
                    id=uuid.uuid5(
                        version_id,
                        f"{item.source_id}:{item.target_id}:{item.kind}",
                    ),
                    group_version_id=version_id,
                    source_id=item.source_id,
                    target_id=item.target_id,
                    kind=item.kind,
                    weight=item.weight,
                )
                for item in artifact.graph_edges
            ]
        )
        await session.flush()

    def _materialize_frozen_vault(
        self,
        version_id: uuid.UUID,
        source: CompileInput,
        artifact: CompiledArtifact,
    ) -> Path:
        frozen_root = Path(self.settings.provider_workspace_path) / "frozen"
        frozen_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        destination = frozen_root / str(version_id)
        if destination.exists():
            raise RuntimeError("frozen Group version workspace already exists")
        temporary = Path(tempfile.mkdtemp(prefix=f".{version_id}-", dir=frozen_root))
        try:
            for grant in source.grants:
                alias = hashlib.sha256(str(grant.grant_id).encode()).hexdigest()[:16]
                for file in grant.files:
                    safe = PurePosixPath(file.path)
                    if safe.is_absolute() or any(part in {"", ".", ".."} for part in safe.parts):
                        raise RuntimeError("unsafe compiler source path")
                    target = temporary / alias / Path(*safe.parts)
                    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                    target.write_text(file.content, encoding="utf-8", newline="")
                    os.chmod(target, 0o600)
            documents = {item.id: item for item in artifact.documents}
            manifest_files: list[dict[str, object]] = []
            for document in artifact.documents:
                alias = hashlib.sha256(str(document.grant_id).encode()).hexdigest()[:16]
                chunks = [
                    {
                        "chunkId": str(chunk.id),
                        "lineStart": chunk.line_start,
                        "lineEnd": chunk.line_end,
                    }
                    for chunk in artifact.chunks
                    if chunk.document_id == document.id
                ]
                if chunks:
                    manifest_files.append({"path": f"{alias}/{document.path}", "chunks": chunks})
            if len(documents) != len(artifact.documents):
                raise RuntimeError("duplicate compiled document identifiers")
            metadata = temporary / ".group-brain"
            metadata.mkdir(mode=0o700)
            (metadata / "chunk-manifest.json").write_text(
                json.dumps(
                    {
                        "manifestVersion": 1,
                        "groupVersionId": str(version_id),
                        "files": sorted(manifest_files, key=lambda item: str(item["path"])),
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                encoding="utf-8",
            )
            os.replace(temporary, destination)
        except BaseException:
            shutil.rmtree(temporary, ignore_errors=True)
            raise
        return destination

    async def _fail(self, job_id: uuid.UUID, error: Exception) -> None:
        async with self.session_factory() as session, session.begin():
            job = await session.scalar(
                select(CompileJob).where(CompileJob.id == job_id).with_for_update()
            )
            if job is None:
                return
            version = await session.scalar(
                select(GroupBrainVersion)
                .where(GroupBrainVersion.id == job.group_version_id)
                .with_for_update()
            )
            terminal = {
                CompileState.READY,
                CompileState.READY_DEGRADED,
                CompileState.FAILED,
                CompileState.SUPERSEDED,
            }
            now = datetime.now(UTC)
            if job.state not in terminal:
                job.state = CompileState.FAILED
                job.completed_at = now
            if version is not None and version.state not in terminal:
                version.state = CompileState.FAILED
                version.failure_code = type(error).__name__.upper()[:80]
                version.failure_detail = str(error)[:4_000]
            await session.flush()

    @staticmethod
    def _json(value: object) -> dict[str, Any]:
        return cast(
            dict[str, Any],
            json.loads(json.dumps(value, ensure_ascii=False, separators=(",", ":"))),
        )
