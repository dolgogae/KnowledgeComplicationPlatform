from __future__ import annotations

import asyncio
import hashlib
import uuid
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from app.access.auth_service import DEMO_NAMESPACE, DEMO_PERSONAS
from app.access.records import (
    CompileJobRecord,
    GrantRecord,
    GroupRecord,
    MembershipRecord,
    UserRecord,
    VersionRecord,
)
from app.access.records import (
    VaultRecord as AccessVaultRecord,
)
from app.access.repository import InMemoryAccessRepository
from app.compiler.domain import (
    CompiledArtifact,
    CompileInput,
    GrantSnapshot,
    VaultMarkdownFile,
)
from app.compiler.pipeline import KnowledgeCompiler
from app.compiler.validation import validate_artifact
from app.db.enums import CompileState, GrantState, MembershipRole, MembershipState
from app.retrieval.domain import (
    ClaimRecord,
    ConflictRecord,
    EntityRecord,
    EvidenceRecord,
    HealthRecord,
    KnowledgeDnaRecord,
    RetrievalCandidate,
    RetrievalGroup,
    RetrievalVersion,
    TopicShare,
)
from app.retrieval.repository import InMemoryRetrievalRepository
from app.vault_sync.domain import (
    CommitRecord,
    ManifestFile,
    RevisionRecord,
    SyncSessionRecord,
    VaultRecord,
)
from app.vault_sync.manifest import manifest_sha256
from app.vault_sync.object_store import ContentAddressedObjectStore
from app.vault_sync.repository import InMemoryVaultRepository

RUNTIME_NAMESPACE = uuid.UUID("ec2de065-aee8-4978-b53d-bce798c9b62e")
DEMO_GROUP_SLUG = "on-prem-devops"


def runtime_id(name: str) -> uuid.UUID:
    return uuid.uuid5(RUNTIME_NAMESPACE, name)


@dataclass(frozen=True, slots=True)
class PendingCompile:
    job_id: uuid.UUID
    version_id: uuid.UUID
    source: CompileInput


@dataclass(frozen=True, slots=True)
class DemoSeedState:
    group_id: uuid.UUID
    group_slug: str
    policy_epoch: int
    live_version_id: uuid.UUID
    user_ids: dict[str, uuid.UUID]
    vault_ids: dict[str, uuid.UUID]
    alice_grant_id: uuid.UUID
    bob_membership_id: uuid.UUID
    bob_grant_id: uuid.UUID


class AccessBackedRetrievalRepository(InMemoryRetrievalRepository):
    """Retrieval artifacts with policy and live pointers read from access state."""

    def __init__(self, access: InMemoryAccessRepository) -> None:
        super().__init__()
        self.access = access

    def synchronize_group(self, group: GroupRecord) -> None:
        self.groups[group.slug] = RetrievalGroup(
            id=group.id,
            slug=group.slug,
            is_public=group.is_public,
            live_version_id=group.live_version_id,
            policy_epoch=group.policy_epoch,
            denied_vault_ids=frozenset(self.access.denied_vault_ids(group.id)),
        )

    async def pin_group(self, slug: str, version_id: uuid.UUID | None):  # type: ignore[no-untyped-def]
        group = self.access.group_by_slug(slug)
        if group is not None:
            self.synchronize_group(group)
        return await super().pin_group(slug, version_id)

    async def current_policy(self, group_id: uuid.UUID):  # type: ignore[no-untyped-def]
        group = self.access.groups.get(group_id)
        if group is not None:
            self.synchronize_group(group)
        return await super().current_policy(group_id)

    def invalidate_vault(self, group_id: uuid.UUID, vault_id: uuid.UUID) -> set[uuid.UUID]:
        affected = {
            evidence.version_id
            for evidence in self.evidence_records.values()
            if evidence.vault_id == vault_id
            and (version := self.versions.get(evidence.version_id)) is not None
            and version.group_id == group_id
        }
        for version_id in affected:
            self.versions[version_id] = replace(self.versions[version_id], available=False)
            self.fts_order = {
                key: value for key, value in self.fts_order.items() if key[0] != version_id
            }
            self.semantic_order = {
                key: value for key, value in self.semantic_order.items() if key[0] != version_id
            }
        return affected


class AccessBridgedVaultRepository(InMemoryVaultRepository):
    """Vault repository that mirrors identity and HEAD into access governance."""

    def __init__(self, access: InMemoryAccessRepository) -> None:
        super().__init__()
        self.access = access
        self.on_head_changed: Callable[[uuid.UUID], Awaitable[None]] | None = None

    async def create_vault(
        self,
        owner_id: uuid.UUID,
        alias: str,
        *,
        vault_id: uuid.UUID,
        personal_brain_id: uuid.UUID,
        now: datetime,
    ) -> VaultRecord:
        record = await super().create_vault(
            owner_id,
            alias,
            vault_id=vault_id,
            personal_brain_id=personal_brain_id,
            now=now,
        )
        self.access.vaults[record.id] = AccessVaultRecord(
            id=record.id,
            owner_id=record.owner_id,
            alias=record.alias,
            created_at=record.created_at,
            head_revision_id=record.head_revision_id,
        )
        return record

    async def commit_sync_session(
        self,
        owner_id: uuid.UUID,
        session_id: uuid.UUID,
        *,
        revision_id: uuid.UUID,
        file_ids: tuple[uuid.UUID, ...],
        now: datetime,
    ) -> CommitRecord:
        session: SyncSessionRecord = await self.get_sync_session(owner_id, session_id)
        previous_head = self.vaults[session.vault_id].head_revision_id
        result = await super().commit_sync_session(
            owner_id,
            session_id,
            revision_id=revision_id,
            file_ids=file_ids,
            now=now,
        )
        access_vault = self.access.vaults.get(session.vault_id)
        if access_vault is not None:
            access_vault.head_revision_id = result.revision.id
        if previous_head != result.revision.id and self.on_head_changed is not None:
            await self.on_head_changed(session.vault_id)
        return result

    def import_access_vaults(self) -> None:
        for item in self.access.vaults.values():
            if item.id in self.vaults:
                continue
            self.vaults[item.id] = VaultRecord(
                id=item.id,
                owner_id=item.owner_id,
                alias=item.alias,
                head_revision_id=item.head_revision_id,
                created_at=item.created_at,
            )
            self.personal_brains.setdefault(
                item.owner_id,
                runtime_id(f"personal-brain:{item.owner_id}"),
            )


class DemoRuntime:
    """Cohesive in-memory runtime used by demo mode and integration tests."""

    def __init__(
        self,
        access: InMemoryAccessRepository,
        vaults: AccessBridgedVaultRepository,
        object_store: ContentAddressedObjectStore,
        retrieval: AccessBackedRetrievalRepository,
        *,
        compiler: KnowledgeCompiler | None = None,
    ) -> None:
        self.access = access
        self.vaults = vaults
        self.object_store = object_store
        self.retrieval = retrieval
        self.compiler = compiler or KnowledgeCompiler()
        self._seed_lock = asyncio.Lock()
        self.vaults.on_head_changed = self.vault_head_changed

    async def sync_demo_personas(self) -> None:
        self.vaults.import_access_vaults()

    def group_created(self, group: GroupRecord) -> None:
        self.retrieval.synchronize_group(group)

    def policy_changed(
        self,
        group: GroupRecord,
        changed_grants: tuple[GrantRecord, ...],
    ) -> None:
        for grant in self.access.grants.values():
            if grant.group_id != group.id:
                continue
            if grant.state is GrantState.ACTIVE:
                self.vaults.activate_grant(grant.vault_id, group.id)
            else:
                self.vaults.deactivate_grant(grant.vault_id, group.id)
        for grant in changed_grants:
            if grant.state in {GrantState.PAUSED, GrantState.REVOKED}:
                self.retrieval.invalidate_vault(group.id, grant.vault_id)
        self.retrieval.synchronize_group(group)
        self._refresh_queued_source(group.id)

    async def vault_head_changed(self, vault_id: uuid.UUID) -> None:
        group_ids = {
            grant.group_id
            for grant in self.access.grants.values()
            if grant.vault_id == vault_id and grant.state is GrantState.ACTIVE
        }
        for group_id in group_ids:
            self._queue_group(group_id)

    def _refresh_queued_source(self, group_id: uuid.UUID) -> None:
        try:
            source = self._source(group_id)
        except (KeyError, ValueError):
            return
        for job in self.access.compile_jobs.values():
            if job.group_id != group_id or job.state is not CompileState.QUEUED:
                continue
            version = self.access.versions[job.version_id]
            version.policy_epoch = source.policy_epoch
            version.input_checksum = source.input_checksum

    def _queue_group(self, group_id: uuid.UUID) -> CompileJobRecord:
        group = self.access.groups[group_id]
        queued = next(
            (
                job
                for job in self.access.compile_jobs.values()
                if job.group_id == group_id and job.state is CompileState.QUEUED
            ),
            None,
        )
        source = self._source(group_id)
        now = datetime.now(UTC)
        if queued is not None:
            version = self.access.versions[queued.version_id]
            version.policy_epoch = group.policy_epoch
            version.input_checksum = source.input_checksum
            return queued
        sequence = 1 + max(
            (item.sequence for item in self.access.versions.values() if item.group_id == group_id),
            default=0,
        )
        version = VersionRecord(
            id=uuid.uuid4(),
            group_id=group_id,
            sequence=sequence,
            state=CompileState.QUEUED,
            policy_epoch=group.policy_epoch,
            input_checksum=source.input_checksum,
            created_at=now,
            model_ids=dict(source.model_ids),
            prompt_version=source.prompt_version,
            chunker_version=source.chunker_version,
            scoring_version=source.scoring_version,
        )
        job = CompileJobRecord(
            id=uuid.uuid4(),
            group_id=group_id,
            version_id=version.id,
            state=CompileState.QUEUED,
            attempt=0,
            available_at=now,
            created_at=now,
            deduplication_key=f"runtime:{group.policy_epoch}:{source.input_checksum}",
        )
        self.access.versions[version.id] = version
        self.access.compile_jobs[job.id] = job
        return job

    def _source(self, group_id: uuid.UUID) -> CompileInput:
        group = self.access.groups[group_id]
        snapshots: list[GrantSnapshot] = []
        for grant in sorted(self.access.active_grants(group_id), key=lambda item: str(item.id)):
            vault = self.vaults.vaults.get(grant.vault_id)
            if vault is None or vault.head_revision_id is None:
                continue
            revision = self.vaults.revisions[vault.head_revision_id]
            files = tuple(
                VaultMarkdownFile(
                    file_revision_id=runtime_id(f"file:{revision.id}:{entry.path}:{entry.sha256}"),
                    path=entry.path,
                    content=self.object_store.path_for(entry.sha256).read_text(encoding="utf-8"),
                    content_sha256=entry.sha256,
                )
                for entry in revision.files
            )
            snapshots.append(
                GrantSnapshot(
                    grant_id=grant.id,
                    vault_source_id=vault.id,
                    vault_alias=vault.alias,
                    state=grant.state.value,
                    revision_id=revision.id,
                    revision_at=revision.created_at,
                    files=files,
                    reliability=0.9,
                )
            )
        return CompileInput(
            group_id=group_id,
            policy_epoch=group.policy_epoch,
            compiled_at=datetime.now(UTC),
            grants=tuple(snapshots),
            model_ids=self.compiler.model_ids,
            prompt_version=self.compiler.extraction_provider.prompt_version,
        )

    def start_compile(self, job_id: uuid.UUID | None = None) -> PendingCompile | None:
        candidates = [
            job
            for job in self.access.compile_jobs.values()
            if job.state is CompileState.QUEUED and (job_id is None or job.id == job_id)
        ]
        if not candidates:
            return None
        job = min(
            candidates,
            key=lambda item: (self.access.versions[item.version_id].sequence, str(item.id)),
        )
        version = self.access.versions[job.version_id]
        source = self._source(job.group_id)
        version.policy_epoch = source.policy_epoch
        version.input_checksum = source.input_checksum
        version.state = CompileState.BUILDING
        job.state = CompileState.BUILDING
        job.attempt += 1
        return PendingCompile(job.id, version.id, source)

    def finish_compile(
        self,
        pending: PendingCompile,
        *,
        fail: bool = False,
    ) -> VersionRecord:
        version = self.access.versions[pending.version_id]
        job = self.access.compile_jobs[pending.job_id]
        group = self.access.groups[version.group_id]
        if version.state is CompileState.SUPERSEDED:
            return version
        if fail:
            version.state = CompileState.FAILED
            job.state = CompileState.FAILED
            return version
        try:
            artifact = self.compiler.compile(version.id, pending.source)
            validate_artifact(artifact, pending.source)
            current = self._source(version.group_id)
            if (
                group.policy_epoch != pending.source.policy_epoch
                or current.input_checksum != pending.source.input_checksum
                or version.state is not CompileState.BUILDING
            ):
                version.state = CompileState.SUPERSEDED
                job.state = CompileState.SUPERSEDED
                return version
            version.state = CompileState.VALIDATING
            job.state = CompileState.VALIDATING
            self._install_artifact(group, version, artifact)
        except Exception:
            version.state = CompileState.FAILED
            job.state = CompileState.FAILED
            return version
        version.state = (
            CompileState.READY_DEGRADED if artifact.degraded_engines else CompileState.READY
        )
        job.state = version.state
        version.ready_at = datetime.now(UTC)
        version.health_score = artifact.health.score
        version.knowledge_dna = {
            "topics": [
                {"name": topic.label, "share": topic.share}
                for topic in artifact.knowledge_dna.top_topics
            ],
            "entityTypes": dict(artifact.knowledge_dna.entity_type_distribution),
            "sourceDiversity": artifact.knowledge_dna.source_diversity.normalized_entropy,
            "freshness": artifact.knowledge_dna.freshness.mean,
            "conflictRatio": artifact.knowledge_dna.conflict_ratio,
        }
        version.degraded_engines = list(artifact.degraded_engines)
        group.live_version_id = version.id
        self.retrieval.synchronize_group(group)
        return version

    def compile_next(self, *, fail: bool = False) -> VersionRecord | None:
        pending = self.start_compile()
        return None if pending is None else self.finish_compile(pending, fail=fail)

    def _install_artifact(
        self,
        group: GroupRecord,
        version: VersionRecord,
        artifact: CompiledArtifact,
    ) -> None:
        dna = artifact.knowledge_dna
        health = artifact.health
        self.retrieval.versions[version.id] = RetrievalVersion(
            id=version.id,
            group_id=group.id,
            state=(
                CompileState.READY_DEGRADED if artifact.degraded_engines else CompileState.READY
            ),
            policy_epoch=artifact.policy_epoch,
            knowledge_dna=KnowledgeDnaRecord(
                topics=tuple(TopicShare(item.label, item.share) for item in dna.top_topics),
                entity_types=dict(dna.entity_type_distribution),
                source_diversity=dna.source_diversity.normalized_entropy,
                freshness=dna.freshness.mean,
                conflict_ratio=dna.conflict_ratio,
            ),
            health=HealthRecord(
                score=health.score,
                provenance_completeness=health.provenance_completeness,
                extraction_coverage=health.extraction_coverage,
                source_diversity=health.source_diversity,
                freshness=health.freshness,
                consistency=health.consistency,
            ),
            degraded_engines=artifact.degraded_engines,
        )
        for entity_item in artifact.entities:
            self.retrieval.entities[entity_item.id] = EntityRecord(
                entity_item.id,
                version.id,
                entity_item.name,
                entity_item.entity_type,
            )
        for claim_item in artifact.claims:
            self.retrieval.claims[claim_item.id] = ClaimRecord(
                id=claim_item.id,
                version_id=version.id,
                subject_entity_id=claim_item.subject_entity_id,
                subject=claim_item.subject_text,
                predicate=claim_item.predicate,
                object_text=claim_item.object_text,
                confidence=claim_item.confidence,
                evidence_ids=claim_item.evidence_ids,
                conflict_set_id=claim_item.conflict_set_id,
            )
        for conflict_item in artifact.conflict_sets:
            self.retrieval.conflicts[conflict_item.id] = ConflictRecord(
                conflict_item.id,
                version.id,
                conflict_item.subject_text,
                conflict_item.predicate,
                conflict_item.claim_ids,
            )
        for evidence_item in artifact.evidence:
            self.retrieval.evidence_records[evidence_item.id] = EvidenceRecord(
                id=evidence_item.id,
                version_id=version.id,
                claim_id=evidence_item.claim_id,
                chunk_id=evidence_item.chunk_id,
                vault_id=evidence_item.vault_source_id,
                vault_alias=evidence_item.vault_alias,
                path=evidence_item.path,
                heading=evidence_item.heading,
                line_start=evidence_item.line_start,
                line_end=evidence_item.line_end,
                quote=evidence_item.quote,
                revision_id=evidence_item.vault_revision_id,
                revision_at=evidence_item.revision_at,
                freshness=evidence_item.freshness,
            )
        evidence_by_candidate: dict[tuple[uuid.UUID, uuid.UUID], list[uuid.UUID]] = defaultdict(
            list
        )
        for evidence_item in artifact.evidence:
            evidence_by_candidate[(evidence_item.chunk_id, evidence_item.claim_id)].append(
                evidence_item.id
            )
        claims = {item.id: item for item in artifact.claims}
        evidence = {item.id: item for item in artifact.evidence}
        chunks = {item.id: item for item in artifact.chunks}
        for (chunk_id, claim_id), evidence_ids in evidence_by_candidate.items():
            claim = claims[claim_id]
            source = evidence[evidence_ids[0]]
            chunk = chunks[chunk_id]
            self.retrieval.candidates[(version.id, chunk_id)] = RetrievalCandidate(
                chunk_id=chunk_id,
                version_id=version.id,
                vault_id=source.vault_source_id,
                claim_id=claim_id,
                evidence_ids=tuple(sorted(evidence_ids)),
                bm25=1.0 / (chunk.ordinal + 1),
                semantic=1.0,
                graph=0.5,
                memory=0.5,
                confidence=claim.confidence,
                interference=1.0 if claim.conflict_set_id is not None else 0.0,
                conflict_set_id=claim.conflict_set_id,
            )

    async def seed_scenario(self) -> DemoSeedState:
        async with self._seed_lock:
            self._ensure_demo_users()
            await self.sync_demo_personas()
            now = datetime.now(UTC)
            alice_revision = self._seed_revision(
                "alice",
                "runtime.md",
                "# Runtime\nDeploy Service requires Java 17.\n",
                now,
            )
            bob_revision = self._seed_revision(
                "bob",
                "runtime.md",
                "# Runtime\nDeploy Service requires Java 21.\n",
                now,
            )
            users = {login: self.access.user_by_login(login) for login in DEMO_PERSONAS}
            if any(user is None for user in users.values()):
                raise RuntimeError("demo personas were not seeded")
            typed_users = {login: user for login, user in users.items() if user is not None}
            group = self.access.group_by_slug(DEMO_GROUP_SLUG)
            if group is None:
                group = GroupRecord(
                    id=runtime_id("group:on-prem-devops"),
                    slug=DEMO_GROUP_SLUG,
                    name="On-Prem DevOps Brain",
                    description="온프레미스 운영 근거와 런타임 충돌 지도",
                    owner_id=typed_users["minji"].id,
                    created_at=now,
                    policy_epoch=1,
                )
                self.access.groups[group.id] = group
            memberships = self._seed_memberships(group, typed_users, now)
            vault_ids = {
                login: uuid.uuid5(DEMO_NAMESPACE, f"vault:{login}") for login in ("alice", "bob")
            }
            alice_grant = self._seed_grant(
                group,
                memberships["alice"],
                vault_ids["alice"],
                alice_revision.id,
                GrantState.ACTIVE,
                now,
            )
            bob_grant = self._seed_grant(
                group,
                memberships["bob"],
                vault_ids["bob"],
                bob_revision.id,
                GrantState.PENDING,
                now,
            )
            self.policy_changed(group, (alice_grant, bob_grant))
            if group.live_version_id is None:
                self._queue_group(group.id)
                compiled = self.compile_next()
                if compiled is None or compiled.state not in {
                    CompileState.READY,
                    CompileState.READY_DEGRADED,
                }:
                    raise RuntimeError("demo seed compile failed")
            if group.live_version_id is None:
                raise RuntimeError("demo seed has no live version")
            return DemoSeedState(
                group_id=group.id,
                group_slug=group.slug,
                policy_epoch=group.policy_epoch,
                live_version_id=group.live_version_id,
                user_ids={login: user.id for login, user in typed_users.items()},
                vault_ids=vault_ids,
                alice_grant_id=alice_grant.id,
                bob_membership_id=memberships["bob"].id,
                bob_grant_id=bob_grant.id,
            )

    def _ensure_demo_users(self) -> None:
        now = datetime.now(UTC)
        for login, display_name in DEMO_PERSONAS.items():
            if self.access.user_by_login(login) is not None:
                continue
            user_id = uuid.uuid5(DEMO_NAMESPACE, f"user:{login}")
            self.access.users[user_id] = UserRecord(
                id=user_id,
                login=login,
                display_name=display_name,
                created_at=now,
                is_demo=True,
            )
            if login != "guest":
                vault_id = uuid.uuid5(DEMO_NAMESPACE, f"vault:{login}")
                self.access.vaults[vault_id] = AccessVaultRecord(
                    id=vault_id,
                    owner_id=user_id,
                    alias=f"{display_name} Vault",
                    created_at=now,
                )
        self.vaults.import_access_vaults()

    def _seed_revision(
        self,
        login: str,
        path: str,
        content: str,
        now: datetime,
    ) -> RevisionRecord:
        vault_id = uuid.uuid5(DEMO_NAMESPACE, f"vault:{login}")
        vault = self.vaults.vaults[vault_id]
        revision_id = runtime_id(f"revision:{login}:initial")
        existing = self.vaults.revisions.get(revision_id)
        if existing is not None:
            return existing
        body = content.encode("utf-8")
        digest = hashlib.sha256(body).hexdigest()
        self.object_store.put_markdown(digest, body, expected_size=len(body))
        files = (ManifestFile(path, digest, len(body)),)
        revision = RevisionRecord(
            id=revision_id,
            vault_id=vault_id,
            parent_revision_id=vault.head_revision_id,
            manifest_sha256=manifest_sha256(files),
            files=files,
            total_bytes=len(body),
            created_at=now,
        )
        self.vaults.revisions[revision.id] = revision
        self.vaults.vaults[vault_id] = replace(vault, head_revision_id=revision.id)
        self.access.vaults[vault_id].head_revision_id = revision.id
        return revision

    def _seed_memberships(
        self,
        group: GroupRecord,
        users: dict[str, UserRecord],
        now: datetime,
    ) -> dict[str, MembershipRecord]:
        result: dict[str, MembershipRecord] = {}
        for login, role, state in (
            ("minji", MembershipRole.OWNER, MembershipState.ACTIVE),
            ("alice", MembershipRole.MEMBER, MembershipState.ACTIVE),
            ("bob", MembershipRole.MEMBER, MembershipState.PENDING),
        ):
            existing = self.access.membership_for(group.id, users[login].id)
            if existing is None:
                existing = MembershipRecord(
                    id=runtime_id(f"membership:{group.slug}:{login}"),
                    group_id=group.id,
                    user_id=users[login].id,
                    role=role,
                    state=state,
                    request_message="Demo seed",
                    created_at=now,
                    decided_by_id=users["minji"].id if state is MembershipState.ACTIVE else None,
                    decided_at=now if state is MembershipState.ACTIVE else None,
                )
                self.access.memberships[existing.id] = existing
            result[login] = existing
        return result

    def _seed_grant(
        self,
        group: GroupRecord,
        membership: MembershipRecord,
        vault_id: uuid.UUID,
        revision_id: uuid.UUID,
        state: GrantState,
        now: datetime,
    ) -> GrantRecord:
        existing = self.access.grant_for(group.id, vault_id)
        if existing is not None:
            return existing
        grant = GrantRecord(
            id=runtime_id(f"grant:{group.slug}:{vault_id}"),
            group_id=group.id,
            vault_id=vault_id,
            membership_id=membership.id,
            state=state,
            request_message="Demo seed",
            policy_epoch=group.policy_epoch,
            created_at=now,
            approved_revision_id=revision_id if state is GrantState.ACTIVE else None,
            decided_by_id=group.owner_id if state is GrantState.ACTIVE else None,
            decided_at=now if state is GrantState.ACTIVE else None,
        )
        self.access.grants[grant.id] = grant
        return grant
