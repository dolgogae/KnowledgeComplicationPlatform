from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.enums import (
    CompileState,
    EngineArtifactState,
    EvidenceStance,
    GrantState,
    MembershipRole,
    MembershipState,
    QueryState,
    SyncSessionState,
)
from app.db.types import Vector


def enum_column(enum_type: type, name: str) -> Enum:
    return Enum(enum_type, name=name, native_enum=True, validate_strings=True)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class User(TimestampMixin, Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    github_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)
    login: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    avatar_url: Mapped[str | None] = mapped_column(String(500))
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")


class Session(TimestampMixin, Base):
    __tablename__ = "sessions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    token_hash: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped[User] = relationship()


class OAuthState(TimestampMixin, Base):
    __tablename__ = "oauth_states"

    state_hash: Mapped[bytes] = mapped_column(LargeBinary(32), primary_key=True)
    return_to: Mapped[str] = mapped_column(String(500), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )


class PersonalApiToken(TimestampMixin, Base):
    __tablename__ = "personal_api_tokens"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    token_prefix: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    token_hash: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True, nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PersonalBrain(TimestampMixin, Base):
    __tablename__ = "personal_brains"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False
    )


class VaultSource(TimestampMixin, Base):
    __tablename__ = "vault_sources"
    __table_args__ = (UniqueConstraint("personal_brain_id", "alias"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    personal_brain_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("personal_brains.id", ondelete="CASCADE"), nullable=False, index=True
    )
    alias: Mapped[str] = mapped_column(String(80), nullable=False)
    head_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("vault_revisions.id", ondelete="RESTRICT", use_alter=True), index=True
    )


class VaultRevision(TimestampMixin, Base):
    __tablename__ = "vault_revisions"
    __table_args__ = (
        UniqueConstraint("vault_source_id", "manifest_sha256"),
        CheckConstraint("file_count >= 0", name="nonnegative_file_count"),
        CheckConstraint(
            "total_bytes >= 0 AND total_bytes <= 104857600", name="revision_size_limit"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    vault_source_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("vault_sources.id", ondelete="CASCADE"), nullable=False, index=True
    )
    parent_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("vault_revisions.id", ondelete="RESTRICT")
    )
    manifest_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    file_count: Mapped[int] = mapped_column(Integer, nullable=False)
    total_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)


class VaultFileRevision(Base):
    __tablename__ = "vault_file_revisions"
    __table_args__ = (
        UniqueConstraint("vault_revision_id", "path"),
        CheckConstraint("size_bytes >= 0 AND size_bytes <= 2097152", name="markdown_size_limit"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    vault_revision_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("vault_revisions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    path: Mapped[str] = mapped_column(Text, nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    object_key: Mapped[str] = mapped_column(String(80), nullable=False)


class SyncSession(TimestampMixin, Base):
    __tablename__ = "sync_sessions"
    __table_args__ = (
        UniqueConstraint("vault_source_id", "idempotency_key"),
        CheckConstraint("total_bytes >= 0 AND total_bytes <= 104857600", name="sync_size_limit"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    vault_source_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("vault_sources.id", ondelete="CASCADE"), nullable=False, index=True
    )
    base_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("vault_revisions.id", ondelete="RESTRICT")
    )
    committed_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("vault_revisions.id", ondelete="RESTRICT")
    )
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False)
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    manifest_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    manifest: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    required_hashes: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    total_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    state: Mapped[SyncSessionState] = mapped_column(
        enum_column(SyncSessionState, "sync_session_state"),
        default=SyncSessionState.OPEN,
        nullable=False,
        index=True,
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    committed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GroupBrain(TimestampMixin, Base):
    __tablename__ = "group_brains"
    __table_args__ = (
        CheckConstraint("policy_epoch >= 0", name="nonnegative_policy_epoch"),
        Index("ix_group_brains_policy_epoch", "policy_epoch"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    slug: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    owner_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    live_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("group_brain_versions.id", ondelete="RESTRICT", use_alter=True), index=True
    )
    policy_epoch: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    is_public: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )


class GroupMembership(TimestampMixin, Base):
    __tablename__ = "group_memberships"
    __table_args__ = (UniqueConstraint("group_brain_id", "user_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_brain_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("group_brains.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[MembershipRole] = mapped_column(
        enum_column(MembershipRole, "membership_role"),
        nullable=False,
        default=MembershipRole.MEMBER,
    )
    state: Mapped[MembershipState] = mapped_column(
        enum_column(MembershipState, "membership_state"),
        nullable=False,
        default=MembershipState.PENDING,
        index=True,
    )
    request_message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ContributionGrant(TimestampMixin, Base):
    __tablename__ = "contribution_grants"
    __table_args__ = (
        UniqueConstraint("group_brain_id", "vault_source_id"),
        Index(
            "ix_contribution_grants_deny_overlay",
            "group_brain_id",
            "vault_source_id",
            "policy_epoch",
            postgresql_where=text("state IN ('PAUSED', 'REVOKED')"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_brain_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("group_brains.id", ondelete="CASCADE"), nullable=False, index=True
    )
    vault_source_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("vault_sources.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    membership_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("group_memberships.id", ondelete="RESTRICT"), nullable=False
    )
    state: Mapped[GrantState] = mapped_column(
        enum_column(GrantState, "grant_state"),
        nullable=False,
        default=GrantState.PENDING,
        index=True,
    )
    request_message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    approved_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("vault_revisions.id", ondelete="RESTRICT")
    )
    policy_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GroupBrainVersion(TimestampMixin, Base):
    __tablename__ = "group_brain_versions"
    __table_args__ = (
        UniqueConstraint(
            "group_brain_id", "sequence", name="uq_group_brain_versions_group_sequence"
        ),
        Index(
            "uq_group_brain_versions_ready_input",
            "group_brain_id",
            "input_checksum",
            unique=True,
            postgresql_where=text("state IN ('READY', 'READY_DEGRADED')"),
        ),
        CheckConstraint("sequence > 0", name="positive_sequence"),
        CheckConstraint("policy_epoch >= 0", name="version_nonnegative_policy_epoch"),
        CheckConstraint(
            "health_score IS NULL OR (health_score >= 0 AND health_score <= 1)", name="health_range"
        ),
        Index("ix_group_brain_versions_policy_epoch", "group_brain_id", "policy_epoch"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_brain_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("group_brains.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[CompileState] = mapped_column(
        enum_column(CompileState, "compile_state"),
        nullable=False,
        default=CompileState.QUEUED,
        index=True,
    )
    policy_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False)
    input_checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    artifact_checksum: Mapped[str | None] = mapped_column(String(64))
    model_ids: Mapped[dict[str, str]] = mapped_column(JSONB, nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(80), nullable=False)
    chunker_version: Mapped[str] = mapped_column(String(80), nullable=False)
    scoring_version: Mapped[str] = mapped_column(String(80), nullable=False)
    health_score: Mapped[float | None] = mapped_column(Float)
    health: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    knowledge_dna: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    degraded_engines: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_code: Mapped[str | None] = mapped_column(String(80))
    failure_detail: Mapped[str | None] = mapped_column(Text)


class CompileJob(TimestampMixin, Base):
    __tablename__ = "compile_jobs"
    __table_args__ = (
        UniqueConstraint("group_brain_id", "deduplication_key"),
        CheckConstraint("attempt >= 0", name="nonnegative_attempt"),
        Index(
            "ix_compile_jobs_poll",
            "state",
            "available_at",
            postgresql_where=text("state = 'QUEUED'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_brain_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("group_brains.id", ondelete="CASCADE"), nullable=False, index=True
    )
    group_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("group_brain_versions.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    source_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("vault_revisions.id", ondelete="RESTRICT")
    )
    deduplication_key: Mapped[str] = mapped_column(String(120), nullable=False)
    state: Mapped[CompileState] = mapped_column(
        enum_column(CompileState, "compile_state"),
        nullable=False,
        default=CompileState.QUEUED,
        index=True,
    )
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    locked_by: Mapped[str | None] = mapped_column(String(120))
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EngineArtifact(TimestampMixin, Base):
    __tablename__ = "engine_artifacts"
    __table_args__ = (UniqueConstraint("group_version_id", "engine"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("group_brain_versions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    engine: Mapped[str] = mapped_column(String(80), nullable=False)
    state: Mapped[EngineArtifactState] = mapped_column(
        enum_column(EngineArtifactState, "engine_artifact_state"), nullable=False
    )
    checksum: Mapped[str | None] = mapped_column(String(64))
    location: Mapped[str | None] = mapped_column(Text)
    build_metadata: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (UniqueConstraint("group_version_id", "vault_file_revision_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("group_brain_versions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    contribution_grant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("contribution_grants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    vault_revision_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("vault_revisions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    vault_file_revision_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("vault_file_revisions.id", ondelete="RESTRICT"), nullable=False
    )
    source_cluster_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    path: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str | None] = mapped_column(Text)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)


class Chunk(Base):
    __tablename__ = "chunks"
    __table_args__ = (
        UniqueConstraint("document_id", "ordinal"),
        CheckConstraint("line_start > 0 AND line_end >= line_start", name="valid_line_range"),
        Index("ix_chunks_search_tsv", "search_tsv", postgresql_using="gin"),
        Index(
            "ix_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    heading: Mapped[str | None] = mapped_column(Text)
    line_start: Mapped[int] = mapped_column(Integer, nullable=False)
    line_end: Mapped[int] = mapped_column(Integer, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    search_tsv: Mapped[Any] = mapped_column(TSVECTOR, nullable=False)
    embedding: Mapped[Any | None] = mapped_column(Vector(1536))


class Entity(Base):
    __tablename__ = "entities"
    __table_args__ = (UniqueConstraint("group_version_id", "canonical_key"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("group_brain_versions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    canonical_key: Mapped[str] = mapped_column(String(300), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    entity_type: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


class Claim(Base):
    __tablename__ = "claims"
    __table_args__ = (
        UniqueConstraint("group_version_id", "canonical_key"),
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="confidence_range"),
        CheckConstraint("alpha >= 1 AND beta >= 1", name="bayesian_parameters"),
        Index("ix_claims_subject_predicate", "group_version_id", "subject_text", "predicate"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("group_brain_versions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    subject_entity_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("entities.id", ondelete="SET NULL")
    )
    canonical_key: Mapped[str] = mapped_column(String(64), nullable=False)
    subject_text: Mapped[str] = mapped_column(Text, nullable=False)
    predicate: Mapped[str] = mapped_column(Text, nullable=False)
    object_text: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_object: Mapped[str] = mapped_column(Text, nullable=False)
    alpha: Mapped[float] = mapped_column(Float, nullable=False)
    beta: Mapped[float] = mapped_column(Float, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)


class Evidence(Base):
    __tablename__ = "evidence"
    __table_args__ = (
        UniqueConstraint("claim_id", "chunk_id", "quote_sha256", "stance"),
        CheckConstraint(
            "line_start > 0 AND line_end >= line_start", name="evidence_valid_line_range"
        ),
        CheckConstraint("reliability >= 0 AND reliability <= 1", name="reliability_range"),
        CheckConstraint("entailment >= 0 AND entailment <= 1", name="entailment_range"),
        CheckConstraint("freshness >= 0 AND freshness <= 1", name="evidence_freshness_range"),
        CheckConstraint("independence >= 0 AND independence <= 1", name="independence_range"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    claim_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("claims.id", ondelete="CASCADE"), nullable=False, index=True
    )
    chunk_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("chunks.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    stance: Mapped[EvidenceStance] = mapped_column(
        enum_column(EvidenceStance, "evidence_stance"), nullable=False
    )
    quote: Mapped[str] = mapped_column(Text, nullable=False)
    quote_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    vault_revision_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("vault_revisions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    path: Mapped[str] = mapped_column(Text, nullable=False)
    heading: Mapped[str | None] = mapped_column(Text)
    line_start: Mapped[int] = mapped_column(Integer, nullable=False)
    line_end: Mapped[int] = mapped_column(Integer, nullable=False)
    reliability: Mapped[float] = mapped_column(Float, nullable=False)
    entailment: Mapped[float] = mapped_column(Float, nullable=False)
    freshness: Mapped[float] = mapped_column(Float, nullable=False)
    independence: Mapped[float] = mapped_column(Float, nullable=False)


class ConflictSet(Base):
    __tablename__ = "conflict_sets"
    __table_args__ = (UniqueConstraint("group_version_id", "subject_text", "predicate"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("group_brain_versions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    subject_text: Mapped[str] = mapped_column(Text, nullable=False)
    predicate: Mapped[str] = mapped_column(Text, nullable=False)


class ConflictClaim(Base):
    __tablename__ = "conflict_claims"

    conflict_set_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conflict_sets.id", ondelete="CASCADE"), primary_key=True
    )
    claim_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("claims.id", ondelete="CASCADE"), primary_key=True
    )


class KnowledgeGraphEdge(Base):
    __tablename__ = "graph_edges"
    __table_args__ = (
        UniqueConstraint("group_version_id", "source_id", "target_id", "kind"),
        CheckConstraint("weight >= 0", name="graph_edge_nonnegative_weight"),
        Index("ix_graph_edges_source", "group_version_id", "source_id"),
        Index("ix_graph_edges_target", "group_version_id", "target_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("group_brain_versions.id", ondelete="CASCADE"), nullable=False
    )
    source_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    target_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    kind: Mapped[str] = mapped_column(String(80), nullable=False)
    weight: Mapped[float] = mapped_column(Float, nullable=False)


class QueryRun(TimestampMixin, Base):
    __tablename__ = "query_runs"
    __table_args__ = (CheckConstraint("policy_epoch >= 0", name="query_nonnegative_policy_epoch"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_brain_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("group_brains.id", ondelete="CASCADE"), nullable=False, index=True
    )
    group_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("group_brain_versions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    policy_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    question: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[QueryState] = mapped_column(
        enum_column(QueryState, "query_state"), nullable=False, default=QueryState.RUNNING
    )
    answer: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    score_breakdown: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    confidence: Mapped[float | None] = mapped_column(Float)
    degraded_engines: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rejection_code: Mapped[str | None] = mapped_column(String(80))


class Citation(Base):
    __tablename__ = "citations"
    __table_args__ = (UniqueConstraint("query_run_id", "paragraph_index", "evidence_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    query_run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("query_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    evidence_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evidence.id", ondelete="RESTRICT"), nullable=False
    )
    paragraph_index: Mapped[int] = mapped_column(Integer, nullable=False)


class UsageEvent(Base):
    __tablename__ = "usage_events"
    __table_args__ = (
        CheckConstraint("weight > 0", name="positive_weight"),
        Index("ix_usage_events_group_occurred", "group_brain_id", "occurred_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_brain_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("group_brains.id", ondelete="CASCADE"), nullable=False
    )
    group_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("group_brain_versions.id", ondelete="RESTRICT"), nullable=False
    )
    query_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("query_runs.id", ondelete="SET NULL")
    )
    source_chunk_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("chunks.id", ondelete="RESTRICT"), nullable=False
    )
    target_chunk_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("chunks.id", ondelete="RESTRICT"), nullable=False
    )
    weight: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = (
        Index("ix_audit_events_resource", "resource_type", "resource_id", "occurred_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    group_brain_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("group_brains.id", ondelete="SET NULL"), index=True
    )
    action: Mapped[str] = mapped_column(String(120), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(80), nullable=False)
    resource_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    policy_epoch: Mapped[int | None] = mapped_column(BigInteger)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )
