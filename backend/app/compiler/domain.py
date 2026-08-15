from __future__ import annotations

import hashlib
import json
import math
import uuid
from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, cast

CHUNKER_VERSION = "chunker-v1"
PROMPT_VERSION = "extractor-v1"
SCORING_VERSION = "confidence-v1+activation-v1+health-v1+dna-v1"
COMPILER_NAMESPACE = uuid.UUID("bf1e259e-fcd8-46f0-9388-dd7580152361")


def stable_uuid(*parts: object) -> uuid.UUID:
    """Return a reproducible identifier without relying on insertion order."""

    return uuid.uuid5(COMPILER_NAMESPACE, "\x1f".join(str(part) for part in parts))


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _json_value(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return _json_value(asdict(cast(Any, value)))
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in sorted(value.items())}
    if isinstance(value, StrEnum):
        return str(value)
    return value


def canonical_checksum(value: object) -> str:
    payload = json.dumps(
        _json_value(value), ensure_ascii=False, separators=(",", ":"), sort_keys=True
    )
    return sha256_text(payload)


@dataclass(frozen=True, slots=True)
class VaultMarkdownFile:
    file_revision_id: uuid.UUID
    path: str
    content: str
    content_sha256: str = ""

    def __post_init__(self) -> None:
        digest = hashlib.sha256(self.content.encode("utf-8")).hexdigest()
        if self.content_sha256 and self.content_sha256 != digest:
            raise ValueError(f"content checksum does not match {self.path}")
        object.__setattr__(self, "content_sha256", digest)
        if not self.path.endswith(".md") or self.path.startswith("/"):
            raise ValueError("compiler input must be a relative Markdown path")


@dataclass(frozen=True, slots=True)
class GrantSnapshot:
    grant_id: uuid.UUID
    vault_source_id: uuid.UUID
    vault_alias: str
    state: str
    revision_id: uuid.UUID
    revision_at: datetime
    files: tuple[VaultMarkdownFile, ...]
    reliability: float = 0.5

    def __post_init__(self) -> None:
        if not 0 <= self.reliability <= 1:
            raise ValueError("reliability must be between zero and one")
        if self.revision_at.tzinfo is None:
            raise ValueError("revision_at must be timezone-aware")
        ordered = tuple(sorted(self.files, key=lambda item: item.path.encode("utf-8")))
        if len({item.path for item in ordered}) != len(ordered):
            raise ValueError("duplicate paths are not allowed in a grant snapshot")
        object.__setattr__(self, "files", ordered)


@dataclass(frozen=True, slots=True)
class CompileInput:
    group_id: uuid.UUID
    policy_epoch: int
    compiled_at: datetime
    grants: tuple[GrantSnapshot, ...]
    model_ids: tuple[tuple[str, str], ...]
    prompt_version: str = PROMPT_VERSION
    chunker_version: str = CHUNKER_VERSION
    scoring_version: str = SCORING_VERSION

    def __post_init__(self) -> None:
        if self.policy_epoch < 0:
            raise ValueError("policy_epoch cannot be negative")
        if self.compiled_at.tzinfo is None:
            raise ValueError("compiled_at must be timezone-aware")
        active = tuple(grant for grant in self.grants if grant.state == "ACTIVE")
        active = tuple(sorted(active, key=lambda grant: str(grant.grant_id)))
        object.__setattr__(self, "grants", active)
        object.__setattr__(self, "model_ids", tuple(sorted(self.model_ids)))

    @property
    def allowed_grant_ids(self) -> frozenset[uuid.UUID]:
        return frozenset(grant.grant_id for grant in self.grants)

    @property
    def input_checksum(self) -> str:
        frozen = {
            "group_id": self.group_id,
            "policy_epoch": self.policy_epoch,
            "grants": [
                {
                    "grant_id": grant.grant_id,
                    "vault_source_id": grant.vault_source_id,
                    "revision_id": grant.revision_id,
                    "files": [
                        (file.path, file.file_revision_id, file.content_sha256)
                        for file in grant.files
                    ],
                }
                for grant in self.grants
            ],
            "model_ids": self.model_ids,
            "prompt_version": self.prompt_version,
            "chunker_version": self.chunker_version,
            "scoring_version": self.scoring_version,
        }
        return canonical_checksum(frozen)

    @property
    def configuration_checksums(self) -> tuple[tuple[str, str], ...]:
        return (
            ("models", canonical_checksum(self.model_ids)),
            ("prompt", sha256_text(self.prompt_version)),
            ("chunker", sha256_text(self.chunker_version)),
            ("scoring", sha256_text(self.scoring_version)),
        )


@dataclass(frozen=True, slots=True)
class DocumentRecord:
    id: uuid.UUID
    grant_id: uuid.UUID
    vault_source_id: uuid.UUID
    vault_alias: str
    revision_id: uuid.UUID
    revision_at: datetime
    file_revision_id: uuid.UUID
    path: str
    title: str | None
    content_sha256: str
    normalized_content_sha256: str
    source_cluster_id: str


@dataclass(frozen=True, slots=True)
class ChunkRecord:
    id: uuid.UUID
    document_id: uuid.UUID
    ordinal: int
    heading: str | None
    line_start: int
    line_end: int
    token_count: int
    source_token_count: int
    overlap_token_count: int
    content: str
    source_text: str
    content_sha256: str
    embedding: tuple[float, ...]
    topic_id: str
    topic_label: str


@dataclass(frozen=True, slots=True)
class EntityRecord:
    id: uuid.UUID
    canonical_key: str
    name: str
    entity_type: str


class EvidencePolarity(StrEnum):
    SUPPORTS = "SUPPORTS"
    CONTRADICTS = "CONTRADICTS"


@dataclass(frozen=True, slots=True)
class EvidenceRecord:
    id: uuid.UUID
    claim_id: uuid.UUID
    chunk_id: uuid.UUID
    grant_id: uuid.UUID
    vault_source_id: uuid.UUID
    vault_alias: str
    vault_revision_id: uuid.UUID
    revision_at: datetime
    path: str
    heading: str | None
    line_start: int
    line_end: int
    quote: str
    quote_sha256: str
    source_checksum: str
    source_cluster_id: str
    stance: EvidencePolarity
    reliability: float
    entailment: float
    freshness: float
    independence: float
    verified_quote: bool

    @property
    def weight(self) -> float:
        return self.reliability * self.entailment * self.freshness * self.independence


@dataclass(frozen=True, slots=True)
class ClaimRecord:
    id: uuid.UUID
    canonical_key: str
    subject_entity_id: uuid.UUID
    subject_text: str
    predicate: str
    object_text: str
    normalized_object: str
    alpha: float
    beta: float
    confidence: float
    evidence_ids: tuple[uuid.UUID, ...]
    conflict_set_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class ConflictSetRecord:
    id: uuid.UUID
    subject_text: str
    predicate: str
    claim_ids: tuple[uuid.UUID, ...]


@dataclass(frozen=True, slots=True)
class GraphEdge:
    source_id: uuid.UUID
    target_id: uuid.UUID
    weight: float
    kind: str


@dataclass(frozen=True, slots=True)
class KnowledgeTopic:
    topic_id: str
    label: str
    share: float


@dataclass(frozen=True, slots=True)
class SourceDiversity:
    cluster_count: int
    normalized_entropy: float


@dataclass(frozen=True, slots=True)
class FreshnessProfile:
    mean: float
    age_buckets: tuple[tuple[str, float], ...]


@dataclass(frozen=True, slots=True)
class KnowledgeDnaRecord:
    top_topics: tuple[KnowledgeTopic, ...]
    entity_type_distribution: tuple[tuple[str, float], ...]
    source_diversity: SourceDiversity
    freshness: FreshnessProfile
    conflict_ratio: float
    version: str = "dna-v1"


@dataclass(frozen=True, slots=True)
class HealthRecord:
    provenance_completeness: float
    extraction_coverage: float
    source_diversity: float
    freshness: float
    consistency: float
    score: float
    version: str = "health-v1"


@dataclass(frozen=True, slots=True)
class RejectedExtraction:
    chunk_id: uuid.UUID
    path: str
    quote: str
    reason: str


@dataclass(frozen=True, slots=True)
class CompiledArtifact:
    version_id: uuid.UUID
    group_id: uuid.UUID
    policy_epoch: int
    input_checksum: str
    model_ids: tuple[tuple[str, str], ...]
    prompt_version: str
    chunker_version: str
    scoring_version: str
    configuration_checksums: tuple[tuple[str, str], ...]
    documents: tuple[DocumentRecord, ...]
    chunks: tuple[ChunkRecord, ...]
    entities: tuple[EntityRecord, ...]
    claims: tuple[ClaimRecord, ...]
    evidence: tuple[EvidenceRecord, ...]
    conflict_sets: tuple[ConflictSetRecord, ...]
    graph_edges: tuple[GraphEdge, ...]
    knowledge_dna: KnowledgeDnaRecord
    health: HealthRecord
    rejected_extractions: tuple[RejectedExtraction, ...] = ()
    degraded_engines: tuple[str, ...] = ()
    baseline_valid: bool = True
    canonical_checksums: tuple[tuple[str, str], ...] = field(default=())

    @property
    def artifact_checksum(self) -> str:
        return canonical_checksum(self)


def ensure_finite_probability(value: float, name: str) -> float:
    if not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError(f"{name} must be a finite value between zero and one")
    return value
