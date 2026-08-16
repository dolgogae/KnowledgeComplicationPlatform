from __future__ import annotations

import time
import uuid
from dataclasses import replace

import pytest

from app.compiler.domain import EvidencePolarity
from app.compiler.pipeline import KnowledgeCompiler
from app.compiler.providers import (
    DeterministicFakeExtractionProvider,
    ExtractedClaim,
    ExtractionContext,
)
from app.compiler.validation import CompilationValidationError, validate_artifact

from .conftest import make_grant, make_input


def test_fake_extractor_bounds_unbroken_subject_scan() -> None:
    source = "x" * 200_000
    context = ExtractionContext("long.md", None, source, source)

    started = time.perf_counter()
    extracted = DeterministicFakeExtractionProvider().extract(context)

    assert extracted == ()
    assert time.perf_counter() - started < 1


def test_pipeline_preserves_provenance_conflicts_and_duplicate_independence() -> None:
    compiler = KnowledgeCompiler()
    java_17 = "# Runtime\n\nBuild service requires Java 17.\n"
    java_21 = "# Runtime\n\nBuild service requires Java 21.\n"
    alice = make_grant("alice", java_17)
    alice_mirror = make_grant("alice-mirror", java_17)
    bob = make_grant("bob", java_21)
    pending = make_grant("pending", "Pending service requires Java 99.\n", state="PENDING")
    source = make_input(compiler, alice, alice_mirror, bob, pending)

    artifact = compiler.compile(uuid.UUID(int=900), source)
    validate_artifact(artifact, source)

    assert {document.vault_alias for document in artifact.documents} == {
        "alice",
        "alice-mirror",
        "bob",
    }
    alice_clusters = {
        document.source_cluster_id
        for document in artifact.documents
        if document.vault_alias.startswith("alice")
    }
    assert len(alice_clusters) == 1
    assert len(artifact.conflict_sets) == 1
    assert {claim.normalized_object for claim in artifact.claims} == {"java 17", "java 21"}
    conflict = artifact.conflict_sets[0]
    assert set(conflict.claim_ids) == {claim.id for claim in artifact.claims}

    java17_claim = next(claim for claim in artifact.claims if claim.normalized_object == "java 17")
    java17_support = [
        item
        for item in artifact.evidence
        if item.claim_id == java17_claim.id and item.stance == EvidencePolarity.SUPPORTS
    ]
    assert sorted(item.independence for item in java17_support) == [0.0, 1.0]
    assert java17_claim.alpha == pytest.approx(1.8)
    assert java17_claim.beta == pytest.approx(1.8)

    for item in artifact.evidence:
        assert item.path == "runtime.md"
        assert item.heading == "Runtime"
        assert (item.line_start, item.line_end) == (3, 3)
        assert item.vault_revision_id in {
            alice.revision_id,
            alice_mirror.revision_id,
            bob.revision_id,
        }
        assert item.verified_quote
    assert artifact.knowledge_dna.conflict_ratio == 1
    assert artifact.health.consistency == 0
    assert artifact.canonical_checksums
    assert dict(artifact.configuration_checksums) == dict(source.configuration_checksums)


def test_extraction_quote_not_in_source_discards_claim() -> None:
    provider = DeterministicFakeExtractionProvider(
        {
            "bad.md": (
                ExtractedClaim(
                    subject="Build service",
                    predicate="requires",
                    object="Java 99",
                    quote="This quote was fabricated by the provider.",
                ),
            )
        }
    )
    compiler = KnowledgeCompiler(extraction_provider=provider)
    source = make_input(
        compiler,
        make_grant("bad", "# Runtime\n\nOnly verified facts live here.\n", path="bad.md"),
    )
    artifact = compiler.compile(uuid.UUID(int=901), source)

    assert artifact.claims == ()
    assert artifact.evidence == ()
    assert [item.reason for item in artifact.rejected_extractions] == ["QUOTE_NOT_FOUND"]
    validate_artifact(artifact, source)
    assert artifact.health.score == 0
    assert artifact.knowledge_dna.conflict_ratio == 0


def test_semantic_near_duplicates_share_one_independent_source_cluster() -> None:
    scripted_claim = ExtractedClaim(
        subject="Build service",
        predicate="requires",
        object="Java 17",
        quote="Build service requires Java 17.",
    )
    compiler = KnowledgeCompiler(
        extraction_provider=DeterministicFakeExtractionProvider(
            {"first.md": (scripted_claim,), "second.md": (scripted_claim,)}
        )
    )
    shared = " ".join(f"term-{index}" for index in range(120))
    first = f"{shared} Build service requires Java 17.\n"
    second = f"{shared} additional Build service requires Java 17.\n"
    source = make_input(
        compiler,
        make_grant("first", first, path="first.md"),
        make_grant("second", second, path="second.md"),
    )
    artifact = compiler.compile(uuid.UUID(int=903), source)

    assert len({document.source_cluster_id for document in artifact.documents}) == 1
    claim = artifact.claims[0]
    support = [
        item
        for item in artifact.evidence
        if item.claim_id == claim.id and item.stance == EvidencePolarity.SUPPORTS
    ]
    assert sorted(item.independence for item in support) == [0.0, 1.0]


def test_validator_rejects_tampered_provenance() -> None:
    compiler = KnowledgeCompiler()
    source = make_input(
        compiler,
        make_grant("alice", "# Runtime\n\nBuild service requires Java 17.\n"),
    )
    artifact = compiler.compile(uuid.UUID(int=902), source)
    evidence = artifact.evidence[0]
    tampered = replace(artifact, evidence=(replace(evidence, quote="fabricated"),))

    with pytest.raises(CompilationValidationError, match="absent"):
        validate_artifact(tampered, source)
