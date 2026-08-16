"""initial Group Brain schema

Revision ID: 20260815_0001
Revises:
Create Date: 2026-08-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql
from sqlalchemy.types import UserDefinedType

revision: str = "20260815_0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


class Vector(UserDefinedType):
    cache_ok = True

    def __init__(self, dimensions: int) -> None:
        self.dimensions = dimensions

    def get_col_spec(self, **_: object) -> str:
        return f"vector({self.dimensions})"


membership_state = postgresql.ENUM(
    "PENDING", "ACTIVE", "REJECTED", "REVOKED", name="membership_state", create_type=False
)
membership_role = postgresql.ENUM("OWNER", "MEMBER", name="membership_role", create_type=False)
grant_state = postgresql.ENUM(
    "PENDING", "ACTIVE", "PAUSED", "REVOKED", name="grant_state", create_type=False
)
compile_state = postgresql.ENUM(
    "QUEUED",
    "BUILDING",
    "VALIDATING",
    "READY",
    "READY_DEGRADED",
    "FAILED",
    "SUPERSEDED",
    name="compile_state",
    create_type=False,
)
sync_session_state = postgresql.ENUM(
    "OPEN", "COMMITTED", "ABORTED", "EXPIRED", name="sync_session_state", create_type=False
)
engine_artifact_state = postgresql.ENUM(
    "BUILDING", "READY", "FAILED", "DESTROYED", name="engine_artifact_state", create_type=False
)
evidence_stance = postgresql.ENUM(
    "SUPPORTS", "CONTRADICTS", name="evidence_stance", create_type=False
)
query_state = postgresql.ENUM(
    "RUNNING", "COMPLETE", "REJECTED", "FAILED", name="query_state", create_type=False
)


def _uuid(name: str, primary_key: bool = False, nullable: bool = False) -> sa.Column:
    return sa.Column(name, sa.Uuid(), primary_key=primary_key, nullable=nullable)


def _created_at() -> sa.Column:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    bind = op.get_bind()
    for enum_type in (
        membership_state,
        membership_role,
        grant_state,
        compile_state,
        sync_session_state,
        engine_artifact_state,
        evidence_stance,
        query_state,
    ):
        enum_type.create(bind, checkfirst=True)

    op.create_table(
        "users",
        _uuid("id", primary_key=True),
        sa.Column("github_id", sa.BigInteger(), unique=True),
        sa.Column("login", sa.String(80), nullable=False, unique=True),
        sa.Column("display_name", sa.String(120), nullable=False),
        sa.Column("avatar_url", sa.String(500)),
        sa.Column("is_demo", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        _created_at(),
    )
    op.create_table(
        "sessions",
        _uuid("id", primary_key=True),
        _uuid("user_id"),
        sa.Column("token_hash", sa.LargeBinary(32), nullable=False, unique=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        _created_at(),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_sessions_user_id", "sessions", ["user_id"])
    op.create_index("ix_sessions_expires_at", "sessions", ["expires_at"])
    op.create_table(
        "personal_api_tokens",
        _uuid("id", primary_key=True),
        _uuid("user_id"),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("token_prefix", sa.String(16), nullable=False),
        sa.Column("token_hash", sa.LargeBinary(32), nullable=False, unique=True),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("last_used_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        _created_at(),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_personal_api_tokens_user_id", "personal_api_tokens", ["user_id"])
    op.create_index("ix_personal_api_tokens_token_prefix", "personal_api_tokens", ["token_prefix"])
    op.create_table(
        "personal_brains",
        _uuid("id", primary_key=True),
        _uuid("owner_id"),
        _created_at(),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("owner_id"),
    )
    op.create_table(
        "vault_sources",
        _uuid("id", primary_key=True),
        _uuid("personal_brain_id"),
        sa.Column("alias", sa.String(80), nullable=False),
        _uuid("head_revision_id", nullable=True),
        _created_at(),
        sa.ForeignKeyConstraint(["personal_brain_id"], ["personal_brains.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("personal_brain_id", "alias"),
    )
    op.create_index("ix_vault_sources_personal_brain_id", "vault_sources", ["personal_brain_id"])
    op.create_index("ix_vault_sources_head_revision_id", "vault_sources", ["head_revision_id"])
    op.create_table(
        "vault_revisions",
        _uuid("id", primary_key=True),
        _uuid("vault_source_id"),
        _uuid("parent_revision_id", nullable=True),
        sa.Column("manifest_sha256", sa.String(64), nullable=False),
        sa.Column("file_count", sa.Integer(), nullable=False),
        sa.Column("total_bytes", sa.BigInteger(), nullable=False),
        _created_at(),
        sa.CheckConstraint("file_count >= 0", name="ck_vault_revisions_nonnegative_file_count"),
        sa.CheckConstraint(
            "total_bytes >= 0 AND total_bytes <= 104857600",
            name="ck_vault_revisions_revision_size_limit",
        ),
        sa.ForeignKeyConstraint(["vault_source_id"], ["vault_sources.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["parent_revision_id"], ["vault_revisions.id"], ondelete="RESTRICT"
        ),
        sa.UniqueConstraint("vault_source_id", "manifest_sha256"),
    )
    op.create_index("ix_vault_revisions_vault_source_id", "vault_revisions", ["vault_source_id"])
    op.create_foreign_key(
        "fk_vault_sources_head_revision_id_vault_revisions",
        "vault_sources",
        "vault_revisions",
        ["head_revision_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_table(
        "vault_file_revisions",
        _uuid("id", primary_key=True),
        _uuid("vault_revision_id"),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("content_sha256", sa.String(64), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("object_key", sa.String(80), nullable=False),
        sa.CheckConstraint(
            "size_bytes >= 0 AND size_bytes <= 2097152",
            name="ck_vault_file_revisions_markdown_size_limit",
        ),
        sa.ForeignKeyConstraint(["vault_revision_id"], ["vault_revisions.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("vault_revision_id", "path"),
    )
    op.create_index(
        "ix_vault_file_revisions_vault_revision_id", "vault_file_revisions", ["vault_revision_id"]
    )
    op.create_index(
        "ix_vault_file_revisions_content_sha256", "vault_file_revisions", ["content_sha256"]
    )
    op.create_table(
        "sync_sessions",
        _uuid("id", primary_key=True),
        _uuid("vault_source_id"),
        _uuid("base_revision_id", nullable=True),
        _uuid("committed_revision_id", nullable=True),
        sa.Column("idempotency_key", sa.String(200), nullable=False),
        sa.Column("payload_sha256", sa.String(64), nullable=False),
        sa.Column("manifest_sha256", sa.String(64), nullable=False),
        sa.Column("manifest", postgresql.JSONB(), nullable=False),
        sa.Column("required_hashes", postgresql.JSONB(), nullable=False),
        sa.Column("total_bytes", sa.BigInteger(), nullable=False),
        sa.Column("state", sync_session_state, nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("committed_at", sa.DateTime(timezone=True)),
        _created_at(),
        sa.CheckConstraint(
            "total_bytes >= 0 AND total_bytes <= 104857600",
            name="ck_sync_sessions_sync_size_limit",
        ),
        sa.ForeignKeyConstraint(["vault_source_id"], ["vault_sources.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["base_revision_id"], ["vault_revisions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["committed_revision_id"], ["vault_revisions.id"], ondelete="RESTRICT"
        ),
        sa.UniqueConstraint("vault_source_id", "idempotency_key"),
    )
    op.create_index("ix_sync_sessions_vault_source_id", "sync_sessions", ["vault_source_id"])
    op.create_index("ix_sync_sessions_state", "sync_sessions", ["state"])
    op.create_index("ix_sync_sessions_expires_at", "sync_sessions", ["expires_at"])

    op.create_table(
        "group_brains",
        _uuid("id", primary_key=True),
        sa.Column("slug", sa.String(80), nullable=False, unique=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        _uuid("owner_id"),
        _uuid("live_version_id", nullable=True),
        sa.Column("policy_epoch", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("is_public", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        _created_at(),
        sa.CheckConstraint("policy_epoch >= 0", name="ck_group_brains_nonnegative_policy_epoch"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="RESTRICT"),
    )
    op.create_index("ix_group_brains_owner_id", "group_brains", ["owner_id"])
    op.create_index("ix_group_brains_live_version_id", "group_brains", ["live_version_id"])
    op.create_index("ix_group_brains_policy_epoch", "group_brains", ["policy_epoch"])
    op.create_table(
        "group_memberships",
        _uuid("id", primary_key=True),
        _uuid("group_brain_id"),
        _uuid("user_id"),
        sa.Column("role", membership_role, nullable=False),
        sa.Column("state", membership_state, nullable=False),
        sa.Column("request_message", sa.Text(), nullable=False),
        _uuid("decided_by_id", nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        _created_at(),
        sa.ForeignKeyConstraint(["group_brain_id"], ["group_brains.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["decided_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("group_brain_id", "user_id"),
    )
    op.create_index("ix_group_memberships_group_brain_id", "group_memberships", ["group_brain_id"])
    op.create_index("ix_group_memberships_user_id", "group_memberships", ["user_id"])
    op.create_index("ix_group_memberships_state", "group_memberships", ["state"])
    op.create_table(
        "contribution_grants",
        _uuid("id", primary_key=True),
        _uuid("group_brain_id"),
        _uuid("vault_source_id"),
        _uuid("membership_id"),
        sa.Column("state", grant_state, nullable=False),
        sa.Column("request_message", sa.Text(), nullable=False),
        _uuid("approved_revision_id", nullable=True),
        sa.Column("policy_epoch", sa.BigInteger(), nullable=False),
        _uuid("decided_by_id", nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        _created_at(),
        sa.ForeignKeyConstraint(["group_brain_id"], ["group_brains.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["vault_source_id"], ["vault_sources.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["membership_id"], ["group_memberships.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["approved_revision_id"], ["vault_revisions.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["decided_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("group_brain_id", "vault_source_id"),
    )
    op.create_index(
        "ix_contribution_grants_group_brain_id", "contribution_grants", ["group_brain_id"]
    )
    op.create_index(
        "ix_contribution_grants_vault_source_id", "contribution_grants", ["vault_source_id"]
    )
    op.create_index("ix_contribution_grants_state", "contribution_grants", ["state"])
    op.create_index(
        "ix_contribution_grants_deny_overlay",
        "contribution_grants",
        ["group_brain_id", "vault_source_id", "policy_epoch"],
        postgresql_where=sa.text("state IN ('PAUSED', 'REVOKED')"),
    )
    op.create_table(
        "group_brain_versions",
        _uuid("id", primary_key=True),
        _uuid("group_brain_id"),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("state", compile_state, nullable=False),
        sa.Column("policy_epoch", sa.BigInteger(), nullable=False),
        sa.Column("input_checksum", sa.String(64), nullable=False),
        sa.Column("artifact_checksum", sa.String(64)),
        sa.Column("model_ids", postgresql.JSONB(), nullable=False),
        sa.Column("prompt_version", sa.String(80), nullable=False),
        sa.Column("chunker_version", sa.String(80), nullable=False),
        sa.Column("scoring_version", sa.String(80), nullable=False),
        sa.Column("health_score", sa.Float()),
        sa.Column("health", postgresql.JSONB()),
        sa.Column("knowledge_dna", postgresql.JSONB()),
        sa.Column("degraded_engines", postgresql.JSONB(), nullable=False),
        sa.Column("ready_at", sa.DateTime(timezone=True)),
        sa.Column("failure_code", sa.String(80)),
        sa.Column("failure_detail", sa.Text()),
        _created_at(),
        sa.CheckConstraint("sequence > 0", name="ck_group_brain_versions_positive_sequence"),
        sa.CheckConstraint(
            "policy_epoch >= 0", name="ck_group_brain_versions_version_nonnegative_policy_epoch"
        ),
        sa.CheckConstraint(
            "health_score IS NULL OR (health_score >= 0 AND health_score <= 1)",
            name="ck_group_brain_versions_health_range",
        ),
        sa.ForeignKeyConstraint(["group_brain_id"], ["group_brains.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "group_brain_id",
            "sequence",
            name="uq_group_brain_versions_group_sequence",
        ),
        sa.UniqueConstraint(
            "group_brain_id",
            "input_checksum",
            name="uq_group_brain_versions_group_input_checksum",
        ),
    )
    op.create_index(
        "ix_group_brain_versions_group_brain_id", "group_brain_versions", ["group_brain_id"]
    )
    op.create_index("ix_group_brain_versions_state", "group_brain_versions", ["state"])
    op.create_index(
        "ix_group_brain_versions_policy_epoch",
        "group_brain_versions",
        ["group_brain_id", "policy_epoch"],
    )
    op.create_foreign_key(
        "fk_group_brains_live_version_id_group_brain_versions",
        "group_brains",
        "group_brain_versions",
        ["live_version_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_table(
        "compile_jobs",
        _uuid("id", primary_key=True),
        _uuid("group_brain_id"),
        _uuid("group_version_id"),
        _uuid("source_revision_id", nullable=True),
        sa.Column("deduplication_key", sa.String(120), nullable=False),
        sa.Column("state", compile_state, nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("locked_by", sa.String(120)),
        sa.Column("locked_at", sa.DateTime(timezone=True)),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        _created_at(),
        sa.CheckConstraint("attempt >= 0", name="ck_compile_jobs_nonnegative_attempt"),
        sa.ForeignKeyConstraint(["group_brain_id"], ["group_brains.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["group_version_id"], ["group_brain_versions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["source_revision_id"], ["vault_revisions.id"], ondelete="RESTRICT"
        ),
        sa.UniqueConstraint("group_brain_id", "deduplication_key"),
        sa.UniqueConstraint("group_version_id"),
    )
    op.create_index("ix_compile_jobs_group_brain_id", "compile_jobs", ["group_brain_id"])
    op.create_index("ix_compile_jobs_state", "compile_jobs", ["state"])
    op.create_index("ix_compile_jobs_available_at", "compile_jobs", ["available_at"])
    op.create_index(
        "ix_compile_jobs_poll",
        "compile_jobs",
        ["state", "available_at"],
        postgresql_where=sa.text("state = 'QUEUED'"),
    )
    op.create_table(
        "engine_artifacts",
        _uuid("id", primary_key=True),
        _uuid("group_version_id"),
        sa.Column("engine", sa.String(80), nullable=False),
        sa.Column("state", engine_artifact_state, nullable=False),
        sa.Column("checksum", sa.String(64)),
        sa.Column("location", sa.Text()),
        sa.Column("build_metadata", postgresql.JSONB(), nullable=False),
        _created_at(),
        sa.ForeignKeyConstraint(
            ["group_version_id"], ["group_brain_versions.id"], ondelete="CASCADE"
        ),
        sa.UniqueConstraint("group_version_id", "engine"),
    )
    op.create_index(
        "ix_engine_artifacts_group_version_id", "engine_artifacts", ["group_version_id"]
    )

    op.create_table(
        "documents",
        _uuid("id", primary_key=True),
        _uuid("group_version_id"),
        _uuid("contribution_grant_id"),
        _uuid("vault_revision_id"),
        _uuid("vault_file_revision_id"),
        sa.Column("source_cluster_id", sa.String(64), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("title", sa.Text()),
        sa.Column("content_sha256", sa.String(64), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_version_id"], ["group_brain_versions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["contribution_grant_id"], ["contribution_grants.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["vault_revision_id"], ["vault_revisions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["vault_file_revision_id"], ["vault_file_revisions.id"], ondelete="RESTRICT"
        ),
        sa.UniqueConstraint("group_version_id", "vault_file_revision_id"),
    )
    op.create_index("ix_documents_group_version_id", "documents", ["group_version_id"])
    op.create_index("ix_documents_contribution_grant_id", "documents", ["contribution_grant_id"])
    op.create_index("ix_documents_vault_revision_id", "documents", ["vault_revision_id"])
    op.create_index("ix_documents_source_cluster_id", "documents", ["source_cluster_id"])
    op.create_table(
        "chunks",
        _uuid("id", primary_key=True),
        _uuid("document_id"),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("heading", sa.Text()),
        sa.Column("line_start", sa.Integer(), nullable=False),
        sa.Column("line_end", sa.Integer(), nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("content_sha256", sa.String(64), nullable=False),
        sa.Column("search_tsv", postgresql.TSVECTOR(), nullable=False),
        sa.Column("embedding", Vector(1536)),
        sa.CheckConstraint(
            "line_start > 0 AND line_end >= line_start", name="ck_chunks_valid_line_range"
        ),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("document_id", "ordinal"),
    )
    op.create_index("ix_chunks_document_id", "chunks", ["document_id"])
    op.create_index("ix_chunks_content_sha256", "chunks", ["content_sha256"])
    op.create_index("ix_chunks_search_tsv", "chunks", ["search_tsv"], postgresql_using="gin")
    op.create_index(
        "ix_chunks_embedding_hnsw",
        "chunks",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.create_table(
        "entities",
        _uuid("id", primary_key=True),
        _uuid("group_version_id"),
        sa.Column("canonical_key", sa.String(300), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("entity_type", sa.String(100), nullable=False),
        sa.Column("attributes", postgresql.JSONB(), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_version_id"], ["group_brain_versions.id"], ondelete="CASCADE"
        ),
        sa.UniqueConstraint("group_version_id", "canonical_key"),
    )
    op.create_index("ix_entities_group_version_id", "entities", ["group_version_id"])
    op.create_index("ix_entities_entity_type", "entities", ["entity_type"])
    op.create_table(
        "claims",
        _uuid("id", primary_key=True),
        _uuid("group_version_id"),
        _uuid("subject_entity_id", nullable=True),
        sa.Column("canonical_key", sa.String(64), nullable=False),
        sa.Column("subject_text", sa.Text(), nullable=False),
        sa.Column("predicate", sa.Text(), nullable=False),
        sa.Column("object_text", sa.Text(), nullable=False),
        sa.Column("normalized_object", sa.Text(), nullable=False),
        sa.Column("alpha", sa.Float(), nullable=False),
        sa.Column("beta", sa.Float(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.CheckConstraint(
            "confidence >= 0 AND confidence <= 1", name="ck_claims_confidence_range"
        ),
        sa.CheckConstraint("alpha >= 1 AND beta >= 1", name="ck_claims_bayesian_parameters"),
        sa.ForeignKeyConstraint(
            ["group_version_id"], ["group_brain_versions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["subject_entity_id"], ["entities.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("group_version_id", "canonical_key"),
    )
    op.create_index("ix_claims_group_version_id", "claims", ["group_version_id"])
    op.create_index(
        "ix_claims_subject_predicate",
        "claims",
        ["group_version_id", "subject_text", "predicate"],
    )
    op.create_table(
        "evidence",
        _uuid("id", primary_key=True),
        _uuid("claim_id"),
        _uuid("chunk_id"),
        sa.Column("stance", evidence_stance, nullable=False),
        sa.Column("quote", sa.Text(), nullable=False),
        sa.Column("quote_sha256", sa.String(64), nullable=False),
        _uuid("vault_revision_id"),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("heading", sa.Text()),
        sa.Column("line_start", sa.Integer(), nullable=False),
        sa.Column("line_end", sa.Integer(), nullable=False),
        sa.Column("reliability", sa.Float(), nullable=False),
        sa.Column("entailment", sa.Float(), nullable=False),
        sa.Column("freshness", sa.Float(), nullable=False),
        sa.Column("independence", sa.Float(), nullable=False),
        sa.CheckConstraint(
            "line_start > 0 AND line_end >= line_start",
            name="ck_evidence_evidence_valid_line_range",
        ),
        sa.CheckConstraint(
            "reliability >= 0 AND reliability <= 1", name="ck_evidence_reliability_range"
        ),
        sa.CheckConstraint(
            "entailment >= 0 AND entailment <= 1", name="ck_evidence_entailment_range"
        ),
        sa.CheckConstraint(
            "freshness >= 0 AND freshness <= 1", name="ck_evidence_evidence_freshness_range"
        ),
        sa.CheckConstraint(
            "independence >= 0 AND independence <= 1",
            name="ck_evidence_independence_range",
        ),
        sa.ForeignKeyConstraint(["claim_id"], ["claims.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["chunk_id"], ["chunks.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["vault_revision_id"], ["vault_revisions.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("claim_id", "chunk_id", "quote_sha256", "stance"),
    )
    op.create_index("ix_evidence_claim_id", "evidence", ["claim_id"])
    op.create_index("ix_evidence_chunk_id", "evidence", ["chunk_id"])
    op.create_index("ix_evidence_vault_revision_id", "evidence", ["vault_revision_id"])
    op.create_table(
        "conflict_sets",
        _uuid("id", primary_key=True),
        _uuid("group_version_id"),
        sa.Column("subject_text", sa.Text(), nullable=False),
        sa.Column("predicate", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_version_id"], ["group_brain_versions.id"], ondelete="CASCADE"
        ),
        sa.UniqueConstraint("group_version_id", "subject_text", "predicate"),
    )
    op.create_index("ix_conflict_sets_group_version_id", "conflict_sets", ["group_version_id"])
    op.create_table(
        "conflict_claims",
        _uuid("conflict_set_id", primary_key=True),
        _uuid("claim_id", primary_key=True),
        sa.ForeignKeyConstraint(["conflict_set_id"], ["conflict_sets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["claim_id"], ["claims.id"], ondelete="CASCADE"),
    )

    op.create_table(
        "query_runs",
        _uuid("id", primary_key=True),
        _uuid("group_brain_id"),
        _uuid("group_version_id"),
        sa.Column("policy_epoch", sa.BigInteger(), nullable=False),
        _uuid("user_id", nullable=True),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("state", query_state, nullable=False),
        sa.Column("answer", postgresql.JSONB()),
        sa.Column("score_breakdown", postgresql.JSONB()),
        sa.Column("confidence", sa.Float()),
        sa.Column("degraded_engines", postgresql.JSONB(), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column("rejection_code", sa.String(80)),
        _created_at(),
        sa.CheckConstraint(
            "policy_epoch >= 0", name="ck_query_runs_query_nonnegative_policy_epoch"
        ),
        sa.ForeignKeyConstraint(["group_brain_id"], ["group_brains.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["group_version_id"], ["group_brain_versions.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL"),
    )
    op.create_index("ix_query_runs_group_brain_id", "query_runs", ["group_brain_id"])
    op.create_index("ix_query_runs_group_version_id", "query_runs", ["group_version_id"])
    op.create_table(
        "citations",
        _uuid("id", primary_key=True),
        _uuid("query_run_id"),
        _uuid("evidence_id"),
        sa.Column("paragraph_index", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["query_run_id"], ["query_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["evidence_id"], ["evidence.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("query_run_id", "paragraph_index", "evidence_id"),
    )
    op.create_index("ix_citations_query_run_id", "citations", ["query_run_id"])
    op.create_table(
        "usage_events",
        _uuid("id", primary_key=True),
        _uuid("group_brain_id"),
        _uuid("group_version_id"),
        _uuid("query_run_id", nullable=True),
        _uuid("source_chunk_id"),
        _uuid("target_chunk_id"),
        sa.Column("weight", sa.Float(), nullable=False),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("weight > 0", name="ck_usage_events_positive_weight"),
        sa.ForeignKeyConstraint(["group_brain_id"], ["group_brains.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["group_version_id"], ["group_brain_versions.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["query_run_id"], ["query_runs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["source_chunk_id"], ["chunks.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["target_chunk_id"], ["chunks.id"], ondelete="RESTRICT"),
    )
    op.create_index(
        "ix_usage_events_group_occurred", "usage_events", ["group_brain_id", "occurred_at"]
    )
    op.create_table(
        "audit_events",
        _uuid("id", primary_key=True),
        _uuid("actor_user_id", nullable=True),
        _uuid("group_brain_id", nullable=True),
        sa.Column("action", sa.String(120), nullable=False),
        sa.Column("resource_type", sa.String(80), nullable=False),
        _uuid("resource_id", nullable=True),
        sa.Column("policy_epoch", sa.BigInteger()),
        sa.Column("details", postgresql.JSONB(), nullable=False),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["group_brain_id"], ["group_brains.id"], ondelete="SET NULL"),
    )
    op.create_index("ix_audit_events_actor_user_id", "audit_events", ["actor_user_id"])
    op.create_index("ix_audit_events_group_brain_id", "audit_events", ["group_brain_id"])
    op.create_index("ix_audit_events_occurred_at", "audit_events", ["occurred_at"])
    op.create_index(
        "ix_audit_events_resource", "audit_events", ["resource_type", "resource_id", "occurred_at"]
    )

    op.execute(
        """
        CREATE FUNCTION prevent_immutable_row_change() RETURNS trigger AS $$
        BEGIN
          RAISE EXCEPTION '% rows are immutable', TG_TABLE_NAME USING ERRCODE = '55000';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER vault_revisions_immutable
          BEFORE UPDATE OR DELETE ON vault_revisions
          FOR EACH ROW EXECUTE FUNCTION prevent_immutable_row_change();
        """
    )
    op.execute(
        """
        CREATE TRIGGER vault_file_revisions_immutable
          BEFORE UPDATE OR DELETE ON vault_file_revisions
          FOR EACH ROW EXECUTE FUNCTION prevent_immutable_row_change();
        """
    )
    op.execute(
        """
        CREATE FUNCTION guard_group_version_update() RETURNS trigger AS $$
        BEGIN
          IF OLD.state <> 'QUEUED' AND NEW.policy_epoch <> OLD.policy_epoch THEN
            RAISE EXCEPTION 'group version policy_epoch is immutable' USING ERRCODE = '55000';
          END IF;
          IF OLD.state IN ('READY', 'READY_DEGRADED') THEN
            RAISE EXCEPTION 'ready group versions are immutable' USING ERRCODE = '55000';
          END IF;
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE FUNCTION guard_group_version_delete() RETURNS trigger AS $$
        BEGIN
          IF OLD.state IN ('READY', 'READY_DEGRADED') THEN
            RAISE EXCEPTION 'ready group versions are immutable' USING ERRCODE = '55000';
          END IF;
          RETURN OLD;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER group_versions_update_guard
          BEFORE UPDATE ON group_brain_versions
          FOR EACH ROW EXECUTE FUNCTION guard_group_version_update();
        """
    )
    op.execute(
        """
        CREATE TRIGGER group_versions_delete_guard
          BEFORE DELETE ON group_brain_versions
          FOR EACH ROW EXECUTE FUNCTION guard_group_version_delete();
        """
    )
    op.execute(
        """
        CREATE FUNCTION guard_policy_epoch() RETURNS trigger AS $$
        BEGIN
          IF NEW.policy_epoch < OLD.policy_epoch THEN
            RAISE EXCEPTION 'policy_epoch cannot decrease' USING ERRCODE = '23514';
          END IF;
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER group_brains_policy_epoch_guard
          BEFORE UPDATE OF policy_epoch ON group_brains
          FOR EACH ROW EXECUTE FUNCTION guard_policy_epoch();
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS guard_policy_epoch() CASCADE")
    op.execute("DROP FUNCTION IF EXISTS guard_group_version_delete() CASCADE")
    op.execute("DROP FUNCTION IF EXISTS guard_group_version_update() CASCADE")
    op.execute("DROP FUNCTION IF EXISTS prevent_immutable_row_change() CASCADE")
    op.drop_constraint(
        "fk_group_brains_live_version_id_group_brain_versions", "group_brains", type_="foreignkey"
    )
    op.drop_constraint(
        "fk_vault_sources_head_revision_id_vault_revisions", "vault_sources", type_="foreignkey"
    )
    for table in (
        "audit_events",
        "usage_events",
        "citations",
        "query_runs",
        "conflict_claims",
        "conflict_sets",
        "evidence",
        "claims",
        "entities",
        "chunks",
        "documents",
        "engine_artifacts",
        "compile_jobs",
        "group_brain_versions",
        "contribution_grants",
        "group_memberships",
        "group_brains",
        "sync_sessions",
        "vault_file_revisions",
        "vault_revisions",
        "vault_sources",
        "personal_brains",
        "personal_api_tokens",
        "sessions",
        "users",
    ):
        op.drop_table(table)
    bind = op.get_bind()
    for enum_type in (
        query_state,
        evidence_stance,
        engine_artifact_state,
        sync_session_state,
        compile_state,
        grant_state,
        membership_role,
        membership_state,
    ):
        enum_type.drop(bind, checkfirst=True)
