from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import Field, model_validator

from app.schemas.common import ApiModel
from app.schemas.group import KnowledgeDna


class EvidenceSnippet(ApiModel):
    evidence_id: uuid.UUID
    snippet: str = Field(max_length=500)
    vault_alias: str
    path: str
    heading: str | None = None
    line_start: int = Field(gt=0)
    line_end: int = Field(gt=0)
    chunk_id: uuid.UUID
    revision_id: uuid.UUID
    revision_at: datetime

    @model_validator(mode="after")
    def valid_line_range(self) -> EvidenceSnippet:
        if self.line_end < self.line_start:
            raise ValueError("lineEnd must be at or after lineStart")
        return self


class CitationView(EvidenceSnippet):
    id: uuid.UUID


class ExplorerEntity(ApiModel):
    id: uuid.UUID
    name: str
    type: str


class ExplorerClaim(ApiModel):
    id: uuid.UUID
    subject: str
    predicate: str
    object: str
    confidence: float = Field(ge=0, le=1)
    conflict_set_id: uuid.UUID | None = None
    evidence_ids: list[uuid.UUID] = Field(default_factory=list)


class BrainHealth(ApiModel):
    score: float = Field(ge=0, le=1)
    provenance_completeness: float = Field(ge=0, le=1)
    extraction_coverage: float = Field(ge=0, le=1)
    source_diversity: float = Field(ge=0, le=1)
    freshness: float = Field(ge=0, le=1)
    consistency: float = Field(ge=0, le=1)


class ExplorerResponse(ApiModel):
    version_id: uuid.UUID
    policy_epoch: int = Field(ge=0)
    knowledge_dna: KnowledgeDna
    health: BrainHealth
    entities: list[ExplorerEntity]
    claims: list[ExplorerClaim]


class QueryRequest(ApiModel):
    question: str = Field(min_length=1, max_length=4000)
    version_id: uuid.UUID | None = None


class AnswerParagraph(ApiModel):
    text: str = Field(min_length=1)
    citation_ids: list[uuid.UUID] = Field(min_length=1)


class ConflictView(ApiModel):
    conflict_set_id: uuid.UUID
    subject: str
    predicate: str
    claims: list[ExplorerClaim] = Field(min_length=2)


class ScoreBreakdown(ApiModel):
    bm25: float
    semantic: float
    graph: float
    memory: float
    confidence: float
    interference: float
    rrf: float


class QueryResponse(ApiModel):
    version_id: uuid.UUID
    policy_epoch: int = Field(ge=0)
    answer: list[AnswerParagraph]
    citations: list[CitationView]
    conflicts: list[ConflictView] = Field(default_factory=list)
    confidence: float = Field(ge=0, le=1)
    score_breakdown: ScoreBreakdown
    freshness: float = Field(ge=0, le=1)
    degraded_engines: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def citations_exist(self) -> QueryResponse:
        available = {citation.id for citation in self.citations}
        referenced = {
            citation_id for paragraph in self.answer for citation_id in paragraph.citation_ids
        }
        missing = referenced - available
        if missing:
            raise ValueError(
                f"answer references unknown citations: {sorted(str(item) for item in missing)}"
            )
        return self
