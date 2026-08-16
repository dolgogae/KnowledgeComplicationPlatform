from __future__ import annotations

import hashlib
import json
import math
import subprocess
import tarfile
import tempfile
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.access.records import UserRecord
from app.access.records import VaultRecord as AccessVaultRecord
from app.access.repository import InMemoryAccessRepository
from app.compiler.domain import (
    CompiledArtifact,
    CompileInput,
    EvidencePolarity,
    GrantSnapshot,
    VaultMarkdownFile,
    stable_uuid,
)
from app.compiler.orchestration import (
    CompileCoordinator,
    CompileJobRecord,
    CompileVersionRecord,
    GroupCompileState,
    InMemoryCompileRepository,
)
from app.compiler.pipeline import KnowledgeCompiler
from app.config import Settings
from app.db.enums import CompileState, MembershipState
from app.main import create_app
from app.retrieval.domain import (
    ClaimRecord as RetrievalClaim,
)
from app.retrieval.domain import (
    ConflictRecord as RetrievalConflict,
)
from app.retrieval.domain import (
    EntityRecord as RetrievalEntity,
)
from app.retrieval.domain import (
    EvidenceRecord as RetrievalEvidence,
)
from app.retrieval.domain import (
    GeneratedParagraph,
    LlmContext,
    RetrievalCandidate,
    RetrievalGroup,
    RetrievalVersion,
    TopicShare,
)
from app.retrieval.domain import (
    HealthRecord as RetrievalHealth,
)
from app.retrieval.domain import (
    KnowledgeDnaRecord as RetrievalDna,
)
from app.retrieval.mcp import StaticMcpAdapter
from app.retrieval.providers import (
    DeterministicFakeEmbeddingProvider,
    DeterministicFakeLlmProvider,
)
from app.retrieval.repository import InMemoryRetrievalRepository
from app.retrieval.service import RetrievalService
from app.vault_sync.domain import ManifestFile
from app.vault_sync.manifest import manifest_sha256
from app.vault_sync.object_store import ContentAddressedObjectStore
from app.vault_sync.repository import InMemoryVaultRepository
from app.vault_sync.service import VaultSyncService

GROUP_SLUG = "on-prem-devops"
GROUP_NAME = "On-Prem DevOps Brain"
QUESTION = "Which Java runtime is required?"
MCP_ENGINES = ("obsidian-mcp", "arrowhead", "mcpvault", "vaultforge")
E2E_NAMESPACE = uuid.UUID("a3368018-3516-43df-8791-91a7b2ab0aef")


class ScenarioFailure(AssertionError):
    pass


def _require(condition: object, message: str) -> None:
    if not condition:
        raise ScenarioFailure(message)


def _payload(response: httpx.Response, expected: int) -> dict[str, Any]:
    if response.status_code != expected:
        raise ScenarioFailure(
            f"{response.request.method} {response.request.url.path} returned "
            f"{response.status_code}: {response.text}"
        )
    value = response.json()
    if not isinstance(value, dict):
        raise ScenarioFailure("API response must be an object")
    return cast(dict[str, Any], value)


def _cookie(raw: str) -> dict[str, str]:
    return {"cookie": f"gb_session={raw}"}


def _bearer(raw: str) -> dict[str, str]:
    return {"authorization": f"Bearer {raw}"}


def _e2e_uuid(label: str) -> uuid.UUID:
    return uuid.uuid5(E2E_NAMESPACE, label)


@dataclass(frozen=True, slots=True)
class SyncOutcome:
    revision_id: uuid.UUID
    created: bool
    compile_queued: bool
    required_hashes: tuple[str, ...]
    delta: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class ReleaseFeatureStatus:
    state: str
    backup_script: str | None = None
    restore_script: str | None = None
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class ScenarioReport:
    passed: bool
    group_name: str
    personas: tuple[str, ...]
    seed_membership: Mapping[str, str]
    initial_revision_count: int
    unchanged_revision_created: bool
    unchanged_blob_delta: int
    unchanged_compile_job_delta: int
    incremental_required_hashes: int
    incremental_delta: tuple[tuple[str, str], ...]
    version_ids: tuple[str, ...]
    immutable_checksums: tuple[str, ...]
    conflict_objects: tuple[str, ...]
    cited_paragraphs: int
    one_mcp_degraded: tuple[str, ...]
    all_mcp_degraded: tuple[str, ...]
    revocation_query_status: int
    immediate_evidence_status: int
    old_version_status: int
    final_vault_aliases: tuple[str, ...]
    final_policy_epoch: int
    warm_api_p95_ms: float
    warm_retrieval_ms: float
    release_features: ReleaseFeatureStatus

    def as_dict(self) -> dict[str, Any]:
        value = asdict(self)
        return {
            "passed": value["passed"],
            "groupName": value["group_name"],
            "personas": value["personas"],
            "seedMembership": value["seed_membership"],
            "initialRevisionCount": value["initial_revision_count"],
            "unchangedRevisionCreated": value["unchanged_revision_created"],
            "unchangedBlobDelta": value["unchanged_blob_delta"],
            "unchangedCompileJobDelta": value["unchanged_compile_job_delta"],
            "incrementalRequiredHashes": value["incremental_required_hashes"],
            "incrementalDelta": value["incremental_delta"],
            "versionIds": value["version_ids"],
            "versionCount": len(self.version_ids),
            "immutableChecksums": value["immutable_checksums"],
            "conflictObjects": value["conflict_objects"],
            "citedParagraphs": value["cited_paragraphs"],
            "oneMcpDegraded": value["one_mcp_degraded"],
            "allMcpDegraded": value["all_mcp_degraded"],
            "revocationQueryStatus": value["revocation_query_status"],
            "immediateEvidenceStatus": value["immediate_evidence_status"],
            "oldVersionStatus": value["old_version_status"],
            "finalVaultAliases": value["final_vault_aliases"],
            "finalPolicyEpoch": value["final_policy_epoch"],
            "warmApiP95Ms": value["warm_api_p95_ms"],
            "warmRetrievalMs": value["warm_retrieval_ms"],
            "releaseFeatures": value["release_features"],
        }


class DeterministicUuidFactory:
    def __init__(self) -> None:
        self.counter = 0

    def __call__(self) -> uuid.UUID:
        self.counter += 1
        return uuid.uuid5(E2E_NAMESPACE, f"runtime:{self.counter}")


class DeterministicCompileRepository(InMemoryCompileRepository):
    def create_version(self, source: CompileInput) -> CompileVersionRecord:
        with self._mutex:
            sequence = 1 + max(
                (
                    version.sequence
                    for version in self._versions.values()
                    if version.group_id == source.group_id
                ),
                default=0,
            )
            record = CompileVersionRecord(
                stable_uuid("e2e-version", source.group_id, source.input_checksum),
                source.group_id,
                sequence,
                CompileState.QUEUED,
                source,
                source.input_checksum,
            )
            self._versions[record.id] = record
            return record

    def create_job(self, version: CompileVersionRecord) -> CompileJobRecord:
        with self._mutex:
            record = CompileJobRecord(
                stable_uuid("e2e-job", version.id),
                version.group_id,
                version.id,
                CompileState.QUEUED,
            )
            self._jobs[record.id] = record
            return record


class DeterministicCompileCoordinator(CompileCoordinator):
    def __init__(
        self,
        repository: DeterministicCompileRepository,
        compiler: KnowledgeCompiler,
        compiled_at: datetime,
    ) -> None:
        super().__init__(repository, compiler)
        self.compiled_at = compiled_at

    def _source(
        self, group: GroupCompileState, compiled_at: datetime | None = None
    ) -> CompileInput:
        return super()._source(group, compiled_at or self.compiled_at)


class RevokingLlm:
    model_id = "fake-revoking-llm-v1"

    def __init__(self, hook: Callable[[], Awaitable[None]]) -> None:
        self.hook = hook

    async def generate(
        self, question: str, contexts: Sequence[LlmContext]
    ) -> tuple[GeneratedParagraph, ...]:
        del question
        _require(bool(contexts), "revocation race must receive cited context")
        await self.hook()
        first = contexts[0]
        return (GeneratedParagraph("근거 기반 답변", (first.citation_id,)),)


def detect_and_dry_run_release_tools(repository_root: Path) -> ReleaseFeatureStatus:
    release_backup = repository_root / "scripts/backup-release.sh"
    release_restore = repository_root / "scripts/restore-release.sh"
    if release_backup.exists() or release_restore.exists():
        backup_name = "scripts/backup-release.sh"
        restore_name = "scripts/restore-release.sh"
        if not release_backup.is_file() or not release_restore.is_file():
            return ReleaseFeatureStatus(
                "partial",
                backup_name if release_backup.is_file() else None,
                restore_name if release_restore.is_file() else None,
                "backup and restore must be delivered as a pair",
            )
        with tempfile.TemporaryDirectory(prefix="group-brain-recovery-dry-run-") as directory:
            temporary = Path(directory).resolve(strict=True)
            backup_output = temporary / "must-not-be-created"
            backup_result = subprocess.run(
                (str(release_backup), "--output-dir", str(backup_output), "--dry-run"),
                cwd=repository_root,
                check=False,
                capture_output=True,
                text=True,
                timeout=30,
            )
            if backup_result.returncode != 0 or backup_output.exists():
                detail = (backup_result.stderr or backup_result.stdout).strip()[-500:]
                return ReleaseFeatureStatus("failed", backup_name, restore_name, detail)
            fixture = temporary / "valid-backup"
            _write_restore_fixture(fixture)
            restore_result = subprocess.run(
                (str(release_restore), "--backup-dir", str(fixture)),
                cwd=repository_root,
                check=False,
                capture_output=True,
                text=True,
                timeout=30,
            )
            if restore_result.returncode != 0:
                detail = (restore_result.stderr or restore_result.stdout).strip()[-500:]
                return ReleaseFeatureStatus("failed", backup_name, restore_name, detail)
        return ReleaseFeatureStatus("passed", backup_name, restore_name)

    candidates = (
        ("scripts/backup.sh", "scripts/restore.sh"),
        ("scripts/backup-group-brain.sh", "scripts/restore-group-brain.sh"),
        ("scripts/backup-prod.sh", "scripts/restore-prod.sh"),
    )
    for backup_name, restore_name in candidates:
        backup = repository_root / backup_name
        restore = repository_root / restore_name
        if not backup.exists() and not restore.exists():
            continue
        if not backup.is_file() or not restore.is_file():
            return ReleaseFeatureStatus(
                "partial",
                backup_name if backup.is_file() else None,
                restore_name if restore.is_file() else None,
                "backup and restore must be delivered as a pair",
            )
        for script in (backup, restore):
            completed = subprocess.run(
                (str(script), "--dry-run"),
                cwd=repository_root,
                check=False,
                capture_output=True,
                text=True,
                timeout=30,
            )
            if completed.returncode != 0:
                detail = (completed.stderr or completed.stdout).strip()[-500:]
                return ReleaseFeatureStatus(
                    "failed", backup_name, restore_name, f"{script.name}: {detail}"
                )
        return ReleaseFeatureStatus("passed", backup_name, restore_name)
    return ReleaseFeatureStatus(
        "not-available",
        detail="release branch has not supplied dry-run backup/restore tools",
    )


def _write_restore_fixture(directory: Path) -> None:
    directory.mkdir(mode=0o700)
    (directory / "database.dump").write_bytes(b"PGDMP\x01\x0f\x00")
    with tarfile.open(directory / "objects.tar.gz", mode="w:gz"):
        pass
    (directory / "metadata.json").write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "createdAt": "2026-08-15T12:00:00Z",
                "composeProject": "group-brain",
                "postgresDatabase": "group_brain",
            },
            separators=(",", ":"),
        ),
        encoding="utf-8",
    )
    names = ("database.dump", "objects.tar.gz", "metadata.json")
    lines = [
        f"{hashlib.sha256((directory / name).read_bytes()).hexdigest()}  {name}" for name in names
    ]
    (directory / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="ascii")


class MvpScenario:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.now = datetime(2026, 8, 15, 12, 0, tzinfo=UTC)
        self.access = InMemoryAccessRepository()
        self.vaults = InMemoryVaultRepository()
        self.objects = ContentAddressedObjectStore(root / "objects")
        self.sync = VaultSyncService(
            self.vaults,
            self.objects,
            clock=lambda: self.now,
            uuid_factory=DeterministicUuidFactory(),
        )
        self.retrieval = InMemoryRetrievalRepository()
        self.compiler_repository = DeterministicCompileRepository()
        self.compiler = KnowledgeCompiler()
        self.coordinator = DeterministicCompileCoordinator(
            self.compiler_repository, self.compiler, self.now
        )
        self.compile_started = False
        self.application: FastAPI = create_app(
            settings=Settings.model_validate(
                {
                    "demo_mode": True,
                    "session_cookie_secure": False,
                    "ai_provider": "fake",
                    "log_level": "CRITICAL",
                }
            ),
            repository=self.access,
            retrieval_service=RetrievalService(
                self.retrieval,
                DeterministicFakeLlmProvider(),
                DeterministicFakeEmbeddingProvider(),
            ),
            vault_sync_service=self.sync,
            object_store=self.objects,
        )

    def _login(self, client: TestClient, login: str) -> str:
        response = client.post("/v1/auth/demo", json={"username": login})
        _payload(response, 200)
        raw = response.cookies.get("gb_session")
        _require(isinstance(raw, str), f"{login} login did not issue a session")
        return cast(str, raw)

    def _token(self, client: TestClient, session: str, login: str) -> str:
        payload = _payload(
            client.post(
                "/v1/personal-tokens",
                headers=_cookie(session),
                json={"name": f"{login} Obsidian desktop"},
            ),
            201,
        )
        token = payload.get("token")
        _require(isinstance(token, str) and token.startswith("gbp_"), "invalid personal token")
        return cast(str, token)

    def _create_vault(
        self,
        client: TestClient,
        *,
        login: str,
        token: str,
        alias: str,
    ) -> uuid.UUID:
        payload = _payload(
            client.post("/v1/vaults", headers=_bearer(token), json={"alias": alias}),
            201,
        )
        vault_id = uuid.UUID(str(payload["id"]))
        user_record = self.access.user_by_login(login)
        _require(user_record is not None, f"missing seeded user {login}")
        user = cast(UserRecord, user_record)
        for existing_id, existing in tuple(self.access.vaults.items()):
            if existing.owner_id == user.id:
                del self.access.vaults[existing_id]
        self.access.vaults[vault_id] = AccessVaultRecord(
            vault_id,
            user.id,
            alias,
            self.now,
        )
        return vault_id

    def _sync(
        self,
        client: TestClient,
        *,
        token: str,
        vault_id: uuid.UUID,
        base_revision_id: uuid.UUID | None,
        files: Mapping[str, str],
        idempotency_key: str,
    ) -> SyncOutcome:
        encoded = {path: content.encode("utf-8") for path, content in files.items()}
        manifest = tuple(
            ManifestFile(path, hashlib.sha256(encoded[path]).hexdigest(), len(encoded[path]))
            for path in sorted(encoded, key=lambda value: value.encode("utf-8"))
        )
        opened = _payload(
            client.post(
                f"/v1/vaults/{vault_id}/sync-sessions",
                headers={**_bearer(token), "Idempotency-Key": idempotency_key},
                json={
                    "baseRevisionId": None if base_revision_id is None else str(base_revision_id),
                    "manifestSha256": manifest_sha256(manifest),
                    "files": [
                        {"path": item.path, "sha256": item.sha256, "size": item.size}
                        for item in manifest
                    ],
                },
            ),
            201,
        )
        session_id = uuid.UUID(str(opened["id"]))
        required = tuple(cast(list[str], opened["requiredHashes"]))
        content_by_hash = {
            hashlib.sha256(content).hexdigest(): content for content in encoded.values()
        }
        for digest in required:
            response = client.put(
                f"/v1/sync-sessions/{session_id}/files/{digest}",
                headers={**_bearer(token), "Content-Type": "text/markdown; charset=utf-8"},
                content=content_by_hash[digest],
            )
            _require(response.status_code == 204, f"upload failed: {response.text}")
        committed = _payload(
            client.post(
                f"/v1/sync-sessions/{session_id}/commit",
                headers=_bearer(token),
            ),
            200,
        )
        revision = cast(dict[str, Any], committed["revision"])
        revision_id = uuid.UUID(str(revision["id"]))
        self.access.vaults[vault_id].head_revision_id = revision_id
        delta = tuple(
            (str(item["path"]), str(item["kind"]))
            for item in cast(list[dict[str, Any]], opened["delta"])
        )
        return SyncOutcome(
            revision_id,
            bool(committed["created"]),
            bool(committed["compileQueued"]),
            required,
            delta,
        )

    def _object_count(self) -> int:
        return sum(path.is_file() for path in self.objects.root.rglob("*"))

    def _stabilize_group_id(self, original: uuid.UUID) -> uuid.UUID:
        stable = _e2e_uuid("group:on-prem-devops")
        group = self.access.groups.pop(original)
        group.id = stable
        self.access.groups[stable] = group
        for membership in self.access.memberships.values():
            if membership.group_id == original:
                membership.group_id = stable
        for event in self.access.audit_events:
            if event.group_id == original:
                event.group_id = stable
            if event.resource_id == original:
                event.resource_id = stable
        return stable

    def _stabilize_membership_id(self, original: object, login: str) -> str:
        original_id = uuid.UUID(str(original))
        stable = _e2e_uuid(f"membership:{login}")
        membership = self.access.memberships.pop(original_id)
        membership.id = stable
        self.access.memberships[stable] = membership
        for event in self.access.audit_events:
            if event.resource_id == original_id:
                event.resource_id = stable
        return str(stable)

    def _stabilize_grant_id(self, original: object, login: str) -> str:
        original_id = uuid.UUID(str(original))
        stable = _e2e_uuid(f"grant:{login}")
        grant = self.access.grants.pop(original_id)
        grant.id = stable
        self.access.grants[stable] = grant
        for event in self.access.audit_events:
            if event.resource_id == original_id:
                event.resource_id = stable
        return str(stable)

    def _active_snapshots(self, group_id: uuid.UUID) -> tuple[GrantSnapshot, ...]:
        snapshots: list[GrantSnapshot] = []
        for grant in sorted(self.access.active_grants(group_id), key=lambda item: item.id.bytes):
            vault = self.vaults.vaults[grant.vault_id]
            _require(vault.head_revision_id is not None, "active grant has no Vault revision")
            revision = self.vaults.revisions[cast(uuid.UUID, vault.head_revision_id)]
            files = tuple(
                VaultMarkdownFile(
                    stable_uuid("e2e-file", revision.id, item.path, item.sha256),
                    item.path,
                    self.objects.path_for(item.sha256).read_text(encoding="utf-8"),
                    item.sha256,
                )
                for item in revision.files
            )
            snapshots.append(
                GrantSnapshot(
                    grant.id,
                    grant.vault_id,
                    self.access.vaults[grant.vault_id].alias,
                    grant.state.value,
                    revision.id,
                    revision.created_at,
                    files,
                    reliability=0.9,
                )
            )
        return tuple(snapshots)

    def _compile(self, group_id: uuid.UUID, policy_epoch: int) -> CompileVersionRecord:
        snapshots = self._active_snapshots(group_id)
        if not self.compile_started:
            self.compiler_repository.put_group(GroupCompileState(group_id, policy_epoch, snapshots))
            self.compile_started = True
        else:
            self.compiler_repository.replace_policy(group_id, policy_epoch, snapshots)
        job = self.coordinator.enqueue(group_id)
        version = self.coordinator.run(job.id)
        _require(
            version.state in {CompileState.READY, CompileState.READY_DEGRADED},
            f"compile did not activate: {version.state}",
        )
        _require(version.artifact is not None, "ready version has no artifact")
        return version

    def _publish_retrieval(
        self,
        artifact: CompiledArtifact,
        *,
        slug: str,
        denied_vault_ids: frozenset[uuid.UUID] = frozenset(),
    ) -> None:
        self.retrieval.versions[artifact.version_id] = RetrievalVersion(
            artifact.version_id,
            artifact.group_id,
            CompileState.READY_DEGRADED if artifact.degraded_engines else CompileState.READY,
            artifact.policy_epoch,
            RetrievalDna(
                topics=tuple(
                    TopicShare(topic.label, topic.share)
                    for topic in artifact.knowledge_dna.top_topics
                ),
                entity_types=dict(artifact.knowledge_dna.entity_type_distribution),
                source_diversity=artifact.knowledge_dna.source_diversity.normalized_entropy,
                freshness=artifact.knowledge_dna.freshness.mean,
                conflict_ratio=artifact.knowledge_dna.conflict_ratio,
            ),
            RetrievalHealth(
                artifact.health.score,
                artifact.health.provenance_completeness,
                artifact.health.extraction_coverage,
                artifact.health.source_diversity,
                artifact.health.freshness,
                artifact.health.consistency,
            ),
            artifact.degraded_engines,
        )
        self.retrieval.replace_group(
            RetrievalGroup(
                artifact.group_id,
                slug,
                True,
                artifact.version_id,
                artifact.policy_epoch,
                denied_vault_ids,
            )
        )
        for entity in artifact.entities:
            self.retrieval.entities[entity.id] = RetrievalEntity(
                entity.id, artifact.version_id, entity.name, entity.entity_type
            )
        supporting = tuple(
            evidence
            for evidence in artifact.evidence
            if evidence.stance is EvidencePolarity.SUPPORTS
        )
        supporting_by_claim: dict[uuid.UUID, list[uuid.UUID]] = {}
        for evidence in supporting:
            supporting_by_claim.setdefault(evidence.claim_id, []).append(evidence.id)
            self.retrieval.evidence_records[evidence.id] = RetrievalEvidence(
                evidence.id,
                artifact.version_id,
                evidence.claim_id,
                evidence.chunk_id,
                evidence.vault_source_id,
                evidence.vault_alias,
                evidence.path,
                evidence.heading,
                evidence.line_start,
                evidence.line_end,
                evidence.quote,
                evidence.vault_revision_id,
                evidence.revision_at,
                evidence.freshness,
            )
        claims_by_id = {claim.id: claim for claim in artifact.claims}
        for claim in artifact.claims:
            evidence_ids = tuple(
                sorted(supporting_by_claim.get(claim.id, ()), key=lambda item: item.bytes)
            )
            self.retrieval.claims[claim.id] = RetrievalClaim(
                claim.id,
                artifact.version_id,
                claim.subject_entity_id,
                claim.subject_text,
                claim.predicate,
                claim.object_text,
                claim.confidence,
                evidence_ids,
                claim.conflict_set_id,
            )
        for conflict in artifact.conflict_sets:
            self.retrieval.conflicts[conflict.id] = RetrievalConflict(
                conflict.id,
                artifact.version_id,
                conflict.subject_text,
                conflict.predicate,
                conflict.claim_ids,
            )
        for ordinal, evidence in enumerate(supporting):
            claim = claims_by_id[evidence.claim_id]
            key = (artifact.version_id, evidence.chunk_id)
            self.retrieval.candidates[key] = RetrievalCandidate(
                evidence.chunk_id,
                artifact.version_id,
                evidence.vault_source_id,
                evidence.claim_id,
                (evidence.id,),
                bm25=max(0.1, 1.0 - ordinal * 0.05),
                semantic=max(0.1, 0.9 - ordinal * 0.03),
                graph=0.7,
                memory=0.5,
                confidence=claim.confidence,
                interference=0.2 if claim.conflict_set_id else 0.0,
                conflict_set_id=claim.conflict_set_id,
            )

    def _retrieval_service(
        self, failed_engines: frozenset[str]
    ) -> tuple[RetrievalService, DeterministicFakeLlmProvider]:
        llm = DeterministicFakeLlmProvider()
        adapters = tuple(
            StaticMcpAdapter(
                engine,
                failure=RuntimeError("deterministic provider outage")
                if engine in failed_engines
                else None,
            )
            for engine in MCP_ENGINES
        )
        return (
            RetrievalService(
                self.retrieval,
                llm,
                DeterministicFakeEmbeddingProvider(),
                mcp_adapters=adapters,
            ),
            llm,
        )

    @staticmethod
    def _validate_cited_response(payload: Mapping[str, Any]) -> None:
        required = {
            "versionId",
            "policyEpoch",
            "answer",
            "citations",
            "conflicts",
            "confidence",
            "scoreBreakdown",
            "freshness",
            "degradedEngines",
        }
        _require(required <= payload.keys(), "query response is missing public contract fields")
        citation_ids = {
            str(item["id"]) for item in cast(list[dict[str, Any]], payload["citations"])
        }
        for paragraph in cast(list[dict[str, Any]], payload["answer"]):
            ids = cast(list[str], paragraph["citationIds"])
            _require(bool(ids), "factual answer paragraph has no citation")
            _require(set(ids) <= citation_ids, "answer contains a dangling citation")

    def run(self) -> ScenarioReport:
        with TestClient(self.application) as client:
            sessions = {
                login: self._login(client, login) for login in ("minji", "alice", "bob", "guest")
            }
            alice_token = self._token(client, sessions["alice"], "alice")
            bob_token = self._token(client, sessions["bob"], "bob")
            alice_vault = self._create_vault(
                client, login="alice", token=alice_token, alias="Alice Operations Vault"
            )
            bob_vault = self._create_vault(
                client, login="bob", token=bob_token, alias="Bob Operations Vault"
            )
            group_payload = _payload(
                client.post(
                    "/v1/groups",
                    headers=_cookie(sessions["minji"]),
                    json={
                        "slug": GROUP_SLUG,
                        "name": GROUP_NAME,
                        "description": "온프레미스 운영 근거 지도",
                    },
                ),
                201,
            )
            group_id = self._stabilize_group_id(uuid.UUID(str(group_payload["id"])))
            group_payload["id"] = str(group_id)

            alice_initial = self._sync(
                client,
                token=alice_token,
                vault_id=alice_vault,
                base_revision_id=None,
                files={"Runtime/java.md": "# Runtime\nBuild service requires Java 17.\n"},
                idempotency_key="alice-initial",
            )
            bob_files_10 = {
                "Upgrade/runtime.md": (
                    "# Upgrade\nBuild service requires Java 21.\nCPU rollout ceiling is 10%.\n"
                )
            }
            bob_initial = self._sync(
                client,
                token=bob_token,
                vault_id=bob_vault,
                base_revision_id=None,
                files=bob_files_10,
                idempotency_key="bob-initial",
            )

            alice_membership = _payload(
                client.post(
                    f"/v1/groups/{GROUP_SLUG}/memberships",
                    headers=_cookie(sessions["alice"]),
                    json={"message": "Java 17 운영 근거"},
                ),
                201,
            )
            alice_membership["id"] = self._stabilize_membership_id(alice_membership["id"], "alice")
            _payload(
                client.post(
                    f"/v1/groups/{GROUP_SLUG}/memberships/{alice_membership['id']}/approve",
                    headers=_cookie(sessions["minji"]),
                ),
                200,
            )
            alice_grant = _payload(
                client.post(
                    f"/v1/groups/{GROUP_SLUG}/contributions",
                    headers=_cookie(sessions["alice"]),
                    json={"vaultId": str(alice_vault), "message": "Alice runbook"},
                ),
                201,
            )
            alice_grant["id"] = self._stabilize_grant_id(alice_grant["id"], "alice")
            _payload(
                client.post(
                    f"/v1/groups/{GROUP_SLUG}/contributions/{alice_grant['id']}/approve",
                    headers=_cookie(sessions["minji"]),
                ),
                200,
            )
            self.vaults.activate_grant(alice_vault, group_id)

            bob_membership = _payload(
                client.post(
                    f"/v1/groups/{GROUP_SLUG}/memberships",
                    headers=_cookie(sessions["bob"]),
                    json={"message": "Java 21 migration evidence"},
                ),
                201,
            )
            bob_membership["id"] = self._stabilize_membership_id(bob_membership["id"], "bob")
            _require(
                bob_membership["state"] == MembershipState.PENDING.value, "Bob must be pending"
            )
            active_before_bob = self._active_snapshots(group_id)
            _require(
                {item.vault_source_id for item in active_before_bob} == {alice_vault},
                "pending Bob source entered compiler input",
            )
            seed_membership = {"alice": "ACTIVE", "bob": "PENDING", "guest": "PUBLIC"}

            revision_count = len(self.vaults.revisions)
            blob_count = self._object_count()
            access_jobs = len(self.access.compile_jobs)
            sync_jobs = len(self.vaults.queued_compiles)
            unchanged = self._sync(
                client,
                token=alice_token,
                vault_id=alice_vault,
                base_revision_id=alice_initial.revision_id,
                files={"Runtime/java.md": "# Runtime\nBuild service requires Java 17.\n"},
                idempotency_key="alice-unchanged",
            )
            _require(not unchanged.created, "unchanged manifest created a revision")
            _require(
                not unchanged.required_hashes and not unchanged.delta, "unchanged sync has delta"
            )
            _require(len(self.vaults.revisions) == revision_count, "unchanged sync added revision")
            _require(self._object_count() == blob_count, "unchanged sync added blob")
            _require(
                len(self.access.compile_jobs) == access_jobs, "unchanged sync added access job"
            )
            _require(len(self.vaults.queued_compiles) == sync_jobs, "unchanged sync added sync job")
            unchanged_blob_delta = self._object_count() - blob_count
            unchanged_compile_job_delta = (
                len(self.access.compile_jobs)
                - access_jobs
                + len(self.vaults.queued_compiles)
                - sync_jobs
            )

            _payload(
                client.post(
                    f"/v1/groups/{GROUP_SLUG}/memberships/{bob_membership['id']}/approve",
                    headers=_cookie(sessions["minji"]),
                ),
                200,
            )
            bob_grant = _payload(
                client.post(
                    f"/v1/groups/{GROUP_SLUG}/contributions",
                    headers=_cookie(sessions["bob"]),
                    json={"vaultId": str(bob_vault), "message": "Bob migration runbook"},
                ),
                201,
            )
            bob_grant["id"] = self._stabilize_grant_id(bob_grant["id"], "bob")
            _payload(
                client.post(
                    f"/v1/groups/{GROUP_SLUG}/contributions/{bob_grant['id']}/approve",
                    headers=_cookie(sessions["minji"]),
                ),
                200,
            )
            self.vaults.activate_grant(bob_vault, group_id)
            access_group = self.access.groups[group_id]
            version_one = self._compile(group_id, access_group.policy_epoch)
            artifact_one = cast(CompiledArtifact, version_one.artifact)
            checksum_one = cast(str, version_one.artifact_checksum)
            _require(len(artifact_one.conflict_sets) == 1, "Java conflict was not preserved")
            self._publish_retrieval(artifact_one, slug=GROUP_SLUG)

            bob_files_20 = {
                "Upgrade/runtime.md": (
                    "# Upgrade\nBuild service requires Java 21.\nCPU rollout ceiling is 20%.\n"
                )
            }
            pre_update_blobs = self._object_count()
            incremental = self._sync(
                client,
                token=bob_token,
                vault_id=bob_vault,
                base_revision_id=bob_initial.revision_id,
                files=bob_files_20,
                idempotency_key="bob-10-to-20",
            )
            _require(incremental.created, "Bob incremental sync did not create a revision")
            _require(
                len(incremental.required_hashes) == 1
                and incremental.delta == (("Upgrade/runtime.md", "modify"),),
                "Bob update was not a one-file delta",
            )
            _require(self._object_count() == pre_update_blobs + 1, "incremental sync blob count")
            _require(incremental.compile_queued, "active Bob revision did not enqueue compile")

            version_two = self._compile(group_id, access_group.policy_epoch)
            artifact_two = cast(CompiledArtifact, version_two.artifact)
            checksum_two = cast(str, version_two.artifact_checksum)
            _require(version_two.id != version_one.id, "compile overwrote an immutable version")
            _require(
                self.compiler_repository.get_version(version_one.id).artifact_checksum
                == checksum_one,
                "old version checksum changed after activation",
            )
            _require(
                self.compiler_repository.get_group(group_id).live_version_id == version_two.id,
                "live pointer did not switch atomically",
            )
            self._publish_retrieval(artifact_two, slug=GROUP_SLUG)

            one_service, _ = self._retrieval_service(frozenset({"arrowhead"}))
            self.application.state.retrieval_service = one_service
            one_query_started = time.perf_counter()
            one_query = _payload(
                client.post(f"/v1/groups/{GROUP_SLUG}/query", json={"question": QUESTION}),
                200,
            )
            warm_retrieval_ms = (time.perf_counter() - one_query_started) * 1000
            self._validate_cited_response(one_query)
            conflict_claims = cast(list[dict[str, Any]], one_query["conflicts"])[0]["claims"]
            conflict_objects = tuple(
                sorted(str(item["object"]) for item in cast(list[dict[str, Any]], conflict_claims))
            )
            _require(
                conflict_objects == ("Java 17", "Java 21"),
                "cited query did not preserve both conflict sides",
            )
            _require(one_query["degradedEngines"] == ["arrowhead"], "one-MCP degradation")

            all_service, _ = self._retrieval_service(frozenset(MCP_ENGINES))
            self.application.state.retrieval_service = all_service
            all_query = _payload(
                client.post(f"/v1/groups/{GROUP_SLUG}/query", json={"question": QUESTION}),
                200,
            )
            self._validate_cited_response(all_query)
            _require(
                set(cast(list[str], all_query["degradedEngines"])) == set(MCP_ENGINES),
                "all-MCP failure did not retain baseline answer",
            )

            alice_support = next(
                item
                for item in artifact_two.evidence
                if item.stance is EvidencePolarity.SUPPORTS and item.vault_source_id == alice_vault
            )
            minji_record = self.access.user_by_login("minji")
            _require(minji_record is not None, "missing owner")
            minji = cast(UserRecord, minji_record)

            async def revoke_alice() -> None:
                await self.application.state.governance_service.change_contribution(
                    minji,
                    GROUP_SLUG,
                    uuid.UUID(str(alice_grant["id"])),
                    "revoke",
                )
                current = self.retrieval.groups[GROUP_SLUG]
                changed = self.access.groups[group_id]
                self.retrieval.replace_group(
                    replace(
                        current,
                        policy_epoch=changed.policy_epoch,
                        denied_vault_ids=frozenset({alice_vault}),
                    )
                )

            self.application.state.retrieval_service = RetrievalService(
                self.retrieval,
                RevokingLlm(revoke_alice),
                DeterministicFakeEmbeddingProvider(),
            )
            raced = client.post(f"/v1/groups/{GROUP_SLUG}/query", json={"question": QUESTION})
            race_payload = _payload(raced, 409)
            _require(
                cast(dict[str, Any], race_payload["error"])["code"] == "POLICY_EPOCH_CHANGED",
                "revocation race did not discard answer",
            )
            immediate = client.get(f"/v1/groups/{GROUP_SLUG}/evidence/{alice_support.id}")
            _require(immediate.status_code == 404, "revoked evidence remained visible")

            denied_service, denied_llm = self._retrieval_service(frozenset(MCP_ENGINES))
            self.application.state.retrieval_service = denied_service
            denied_query = _payload(
                client.post(f"/v1/groups/{GROUP_SLUG}/query", json={"question": QUESTION}),
                200,
            )
            _require(
                all(context.vault_id != alice_vault for context in denied_llm.last_contexts),
                "revoked candidate entered LLM payload",
            )
            _require(
                all(
                    item["vaultAlias"] != "Alice Operations Vault"
                    for item in cast(list[dict[str, Any]], denied_query["citations"])
                ),
                "revoked citation remained visible",
            )

            client.cookies.clear()
            unauthenticated = client.get(f"/v1/vaults/{alice_vault}/head")
            guest_denied = client.get(
                f"/v1/vaults/{alice_vault}/head", headers=_cookie(sessions["guest"])
            )
            raw_note = client.get(
                f"/v1/vaults/{alice_vault}/files/Runtime/java.md",
                headers=_cookie(sessions["guest"]),
            )
            _require(unauthenticated.status_code == 401, "anonymous Personal Brain was exposed")
            _require(guest_denied.status_code == 404, "guest accessed another Personal Brain")
            _require(raw_note.status_code == 404, "public raw note endpoint was exposed")

            version_three = self._compile(group_id, self.access.groups[group_id].policy_epoch)
            artifact_three = cast(CompiledArtifact, version_three.artifact)
            final_sources = tuple(sorted({item.vault_alias for item in artifact_three.documents}))
            _require(final_sources == ("Bob Operations Vault",), "recompile retained Alice source")
            _require(
                self.compiler_repository.get_version(version_two.id).artifact_checksum
                == checksum_two,
                "revocation compile mutated the previous version",
            )
            for previous_id in (version_one.id, version_two.id):
                previous = self.retrieval.versions[previous_id]
                self.retrieval.versions[previous_id] = replace(previous, available=False)
            self._publish_retrieval(
                artifact_three,
                slug=GROUP_SLUG,
                denied_vault_ids=frozenset({alice_vault}),
            )
            final_service, _ = self._retrieval_service(frozenset(MCP_ENGINES))
            self.application.state.retrieval_service = final_service
            final_query = _payload(
                client.post(f"/v1/groups/{GROUP_SLUG}/query", json={"question": QUESTION}),
                200,
            )
            _require(final_query["conflicts"] == [], "Bob-only version retained conflict")
            old_version = client.post(
                f"/v1/groups/{GROUP_SLUG}/query",
                json={"question": QUESTION, "versionId": str(version_two.id)},
            )
            _require(old_version.status_code == 410, "revoked version did not return 410")

            latencies: list[float] = []
            for _ in range(25):
                started = time.perf_counter()
                response = client.get(f"/v1/groups/{GROUP_SLUG}")
                _require(response.status_code == 200, "warm public API request failed")
                latencies.append((time.perf_counter() - started) * 1000)
            ordered = sorted(latencies)
            p95_index = max(0, math.ceil(len(ordered) * 0.95) - 1)
            warm_api_p95_ms = ordered[p95_index]

        repository_root = Path(__file__).resolve().parents[3]
        release_features = detect_and_dry_run_release_tools(repository_root)
        return ScenarioReport(
            passed=True,
            group_name=GROUP_NAME,
            personas=("minji", "alice", "bob", "guest"),
            seed_membership=seed_membership,
            initial_revision_count=revision_count,
            unchanged_revision_created=unchanged.created,
            unchanged_blob_delta=unchanged_blob_delta,
            unchanged_compile_job_delta=unchanged_compile_job_delta,
            incremental_required_hashes=len(incremental.required_hashes),
            incremental_delta=incremental.delta,
            version_ids=(str(version_one.id), str(version_two.id), str(version_three.id)),
            immutable_checksums=(checksum_one, checksum_two),
            conflict_objects=conflict_objects,
            cited_paragraphs=len(cast(list[object], one_query["answer"])),
            one_mcp_degraded=tuple(cast(list[str], one_query["degradedEngines"])),
            all_mcp_degraded=tuple(sorted(cast(list[str], all_query["degradedEngines"]))),
            revocation_query_status=raced.status_code,
            immediate_evidence_status=immediate.status_code,
            old_version_status=old_version.status_code,
            final_vault_aliases=final_sources,
            final_policy_epoch=self.access.groups[group_id].policy_epoch,
            warm_api_p95_ms=warm_api_p95_ms,
            warm_retrieval_ms=warm_retrieval_ms,
            release_features=release_features,
        )


def run_scenario(root: Path) -> ScenarioReport:
    root.mkdir(parents=True, exist_ok=True)
    return MvpScenario(root).run()
