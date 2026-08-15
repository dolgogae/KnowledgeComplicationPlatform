from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

import app.db.models  # noqa: F401 - registers declarative metadata
from app.db.base import Base
from app.schemas.knowledge import (
    AnswerParagraph,
    CitationView,
    QueryResponse,
    ScoreBreakdown,
)
from app.schemas.vault import FileManifestEntry, SyncSessionCreate


def test_openapi_contains_required_public_operations() -> None:
    contract = Path(__file__).parents[2] / "packages" / "contracts" / "openapi.yaml"
    document = yaml.safe_load(contract.read_text())
    expected = {
        ("get", "/auth/github/start"),
        ("get", "/auth/github/callback"),
        ("post", "/auth/demo"),
        ("post", "/personal-tokens"),
        ("post", "/vaults"),
        ("get", "/vaults/{vaultId}/head"),
        ("post", "/vaults/{vaultId}/sync-sessions"),
        ("put", "/sync-sessions/{sessionId}/files/{sha256}"),
        ("post", "/sync-sessions/{sessionId}/commit"),
        ("get", "/groups"),
        ("post", "/groups"),
        ("get", "/groups/{slug}/explorer"),
        ("get", "/groups/{slug}/evidence/{evidenceId}"),
        ("post", "/groups/{slug}/query"),
    }
    for method, path in expected:
        assert method in document["paths"][path]

    query_required = set(
        document["components"]["schemas"]["QueryResponse"]["required"]
    )
    assert {
        "versionId",
        "policyEpoch",
        "answer",
        "citations",
        "conflicts",
        "confidence",
        "scoreBreakdown",
        "freshness",
        "degradedEngines",
    } <= query_required


def test_manifest_rejects_unsorted_hidden_and_non_markdown_paths() -> None:
    digest = "a" * 64
    with pytest.raises(ValidationError):
        FileManifestEntry(path=".obsidian/config.md", sha256=digest, size=1)
    with pytest.raises(ValidationError):
        FileManifestEntry(path="notes/image.png", sha256=digest, size=1)
    with pytest.raises(ValidationError):
        SyncSessionCreate(
            manifest_sha256=digest,
            files=[
                FileManifestEntry(path="z.md", sha256=digest, size=1),
                FileManifestEntry(path="a.md", sha256=digest, size=1),
            ],
        )


def test_query_response_rejects_unknown_paragraph_citation() -> None:
    citation_id = uuid.uuid4()
    evidence_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    citation = CitationView(
        id=citation_id,
        evidence_id=evidence_id,
        snippet="Java 17 is required.",
        vault_alias="Alice Vault",
        path="java/runtime.md",
        heading="Runtime",
        line_start=3,
        line_end=3,
        chunk_id=uuid.uuid4(),
        revision_id=uuid.uuid4(),
        revision_at=now,
    )
    common = {
        "version_id": uuid.uuid4(),
        "policy_epoch": 1,
        "citations": [citation],
        "conflicts": [],
        "confidence": 0.75,
        "score_breakdown": ScoreBreakdown(
            bm25=1,
            semantic=1,
            graph=1,
            memory=1,
            confidence=1,
            interference=0,
            rrf=1,
        ),
        "freshness": 1,
        "degraded_engines": [],
    }
    valid = QueryResponse(
        **common,
        answer=[AnswerParagraph(text="Java 17 is required.", citation_ids=[citation_id])],
    )
    assert valid.citations[0].evidence_id == evidence_id
    with pytest.raises(ValidationError, match="unknown citations"):
        QueryResponse(
            **common,
            answer=[AnswerParagraph(text="Unsupported.", citation_ids=[uuid.uuid4()])],
        )


def test_metadata_contains_canonical_and_provenance_tables() -> None:
    tables = set(Base.metadata.tables)
    assert {
        "vault_revisions",
        "vault_file_revisions",
        "group_brain_versions",
        "documents",
        "chunks",
        "entities",
        "claims",
        "evidence",
        "conflict_sets",
        "query_runs",
        "citations",
        "usage_events",
        "audit_events",
    } <= tables
    assert set(Base.metadata.tables["evidence"].c.keys()) >= {
        "vault_revision_id",
        "path",
        "heading",
        "line_start",
        "line_end",
        "chunk_id",
    }
    assert str(Base.metadata.tables["chunks"].c.embedding.type) == "vector(1536)"


def test_migration_guards_immutable_rows_and_policy_epoch() -> None:
    migration = (
        Path(__file__).parents[1]
        / "alembic"
        / "versions"
        / "20260815_0001_initial_group_brain.py"
    ).read_text()
    assert "CREATE EXTENSION IF NOT EXISTS vector" in migration
    assert "vault_revisions_immutable" in migration
    assert "ready group versions are immutable" in migration
    assert "group version policy_epoch is immutable" in migration
    assert "policy_epoch cannot decrease" in migration
    assert "ix_contribution_grants_deny_overlay" in migration
