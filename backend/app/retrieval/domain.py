from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime

from app.db.enums import CompileState
from app.mcp.types import NormalizedSearchResult


@dataclass(frozen=True, slots=True)
class TopicShare:
    name: str
    share: float


@dataclass(frozen=True, slots=True)
class KnowledgeDnaRecord:
    topics: tuple[TopicShare, ...] = ()
    entity_types: dict[str, float] = field(default_factory=dict)
    source_diversity: float = 0.0
    freshness: float = 0.0
    conflict_ratio: float = 0.0


@dataclass(frozen=True, slots=True)
class HealthRecord:
    score: float
    provenance_completeness: float
    extraction_coverage: float
    source_diversity: float
    freshness: float
    consistency: float


@dataclass(frozen=True, slots=True)
class RetrievalGroup:
    id: uuid.UUID
    slug: str
    is_public: bool
    live_version_id: uuid.UUID | None
    policy_epoch: int
    denied_vault_ids: frozenset[uuid.UUID] = frozenset()


@dataclass(frozen=True, slots=True)
class RetrievalVersion:
    id: uuid.UUID
    group_id: uuid.UUID
    state: CompileState
    policy_epoch: int
    knowledge_dna: KnowledgeDnaRecord
    health: HealthRecord
    degraded_engines: tuple[str, ...] = ()
    available: bool = True


@dataclass(frozen=True, slots=True)
class QueryPin:
    group_id: uuid.UUID
    group_slug: str
    version: RetrievalVersion
    policy_epoch: int
    denied_vault_ids: frozenset[uuid.UUID]


@dataclass(frozen=True, slots=True)
class PolicySnapshot:
    policy_epoch: int
    denied_vault_ids: frozenset[uuid.UUID]


@dataclass(frozen=True, slots=True)
class EntityRecord:
    id: uuid.UUID
    version_id: uuid.UUID
    name: str
    entity_type: str


@dataclass(frozen=True, slots=True)
class ClaimRecord:
    id: uuid.UUID
    version_id: uuid.UUID
    subject_entity_id: uuid.UUID | None
    subject: str
    predicate: str
    object_text: str
    confidence: float
    evidence_ids: tuple[uuid.UUID, ...]
    conflict_set_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class ConflictRecord:
    id: uuid.UUID
    version_id: uuid.UUID
    subject: str
    predicate: str
    claim_ids: tuple[uuid.UUID, ...]


@dataclass(frozen=True, slots=True)
class EvidenceRecord:
    id: uuid.UUID
    version_id: uuid.UUID
    claim_id: uuid.UUID
    chunk_id: uuid.UUID
    vault_id: uuid.UUID
    vault_alias: str
    path: str
    heading: str | None
    line_start: int
    line_end: int
    quote: str
    revision_id: uuid.UUID
    revision_at: datetime
    freshness: float


@dataclass(frozen=True, slots=True)
class RetrievalCandidate:
    chunk_id: uuid.UUID
    version_id: uuid.UUID
    vault_id: uuid.UUID
    claim_id: uuid.UUID
    evidence_ids: tuple[uuid.UUID, ...]
    bm25: float = 0.0
    semantic: float = 0.0
    graph: float = 0.0
    memory: float = 0.0
    confidence: float = 0.0
    interference: float = 0.0
    conflict_set_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class BaselineSearchResult:
    fts: tuple[RetrievalCandidate, ...]
    semantic: tuple[RetrievalCandidate, ...]


McpCandidate = NormalizedSearchResult


@dataclass(frozen=True, slots=True)
class RankedCandidate:
    candidate: RetrievalCandidate
    rrf: float
    score: float
    bm25: float
    semantic: float
    graph: float
    memory: float
    confidence: float
    interference: float


@dataclass(frozen=True, slots=True)
class LlmContext:
    citation_id: uuid.UUID
    evidence_id: uuid.UUID
    chunk_id: uuid.UUID
    claim_id: uuid.UUID
    vault_id: uuid.UUID
    claim: str
    snippet: str
    path: str
    heading: str | None


@dataclass(frozen=True, slots=True)
class GeneratedParagraph:
    text: str
    citation_ids: tuple[uuid.UUID, ...]


@dataclass(frozen=True, slots=True)
class ExplorerBundle:
    entities: tuple[EntityRecord, ...]
    claims: tuple[ClaimRecord, ...]
    conflicts: tuple[ConflictRecord, ...]


@dataclass(frozen=True, slots=True)
class SuccessfulQueryRecord:
    question: str
    paragraphs: tuple[GeneratedParagraph, ...]
    cited_evidence_ids: tuple[uuid.UUID, ...]
    activated_chunk_ids: tuple[uuid.UUID, ...]
    score_breakdown: dict[str, float]
    confidence: float
    degraded_engines: tuple[str, ...]
