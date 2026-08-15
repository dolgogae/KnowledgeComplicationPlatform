from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

import pytest

from app.db.enums import CompileState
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
from app.retrieval.providers import (
    DeterministicFakeEmbeddingProvider,
    DeterministicFakeLlmProvider,
)
from app.retrieval.repository import InMemoryRetrievalRepository
from app.retrieval.service import RetrievalService


def u(value: int) -> uuid.UUID:
    return uuid.UUID(int=value)


@dataclass(slots=True)
class SeededRetrieval:
    repository: InMemoryRetrievalRepository
    llm: DeterministicFakeLlmProvider
    service: RetrievalService
    group_id: uuid.UUID
    version_id: uuid.UUID
    alice_vault: uuid.UUID
    bob_vault: uuid.UUID
    conflict_id: uuid.UUID
    alice_claim: uuid.UUID
    bob_claim: uuid.UUID
    alice_evidence: uuid.UUID
    bob_evidence: uuid.UUID
    alice_chunk: uuid.UUID
    bob_chunk: uuid.UUID


@pytest.fixture
def seeded() -> SeededRetrieval:
    repository = InMemoryRetrievalRepository()
    llm = DeterministicFakeLlmProvider()
    group_id = u(1)
    version_id = u(2)
    alice_vault = u(10)
    bob_vault = u(11)
    conflict_id = u(20)
    alice_claim = u(30)
    bob_claim = u(31)
    other_claim = u(32)
    alice_evidence = u(40)
    bob_evidence = u(41)
    other_evidence = u(42)
    alice_chunk = u(50)
    bob_chunk = u(51)
    other_chunk = u(52)
    now = datetime(2026, 8, 15, tzinfo=UTC)
    repository.groups["on-prem-devops"] = RetrievalGroup(
        id=group_id,
        slug="on-prem-devops",
        is_public=True,
        live_version_id=version_id,
        policy_epoch=3,
    )
    repository.versions[version_id] = RetrievalVersion(
        id=version_id,
        group_id=group_id,
        state=CompileState.READY,
        policy_epoch=3,
        knowledge_dna=KnowledgeDnaRecord(
            topics=(TopicShare("Java", 0.7), TopicShare("Kubernetes", 0.3)),
            entity_types={"runtime": 1.0},
            source_diversity=0.8,
            freshness=0.9,
            conflict_ratio=0.2,
        ),
        health=HealthRecord(0.82, 1.0, 0.9, 0.7, 0.8, 0.7),
    )
    entity_id = u(60)
    repository.entities[entity_id] = EntityRecord(entity_id, version_id, "Java", "runtime")
    repository.claims[alice_claim] = ClaimRecord(
        alice_claim,
        version_id,
        entity_id,
        "Java",
        "requires",
        "17",
        0.82,
        (alice_evidence,),
        conflict_id,
    )
    repository.claims[bob_claim] = ClaimRecord(
        bob_claim,
        version_id,
        entity_id,
        "Java",
        "requires",
        "21",
        0.74,
        (bob_evidence,),
        conflict_id,
    )
    repository.claims[other_claim] = ClaimRecord(
        other_claim,
        version_id,
        entity_id,
        "Kubernetes",
        "uses",
        "containerd",
        0.9,
        (other_evidence,),
    )
    repository.conflicts[conflict_id] = ConflictRecord(
        conflict_id,
        version_id,
        "Java",
        "requires",
        (alice_claim, bob_claim),
    )
    repository.evidence_records[alice_evidence] = EvidenceRecord(
        alice_evidence,
        version_id,
        alice_claim,
        alice_chunk,
        alice_vault,
        "Alice Vault",
        "java/runtime.md",
        "Runtime",
        3,
        4,
        "Java 17 is required. " + "A" * 600,
        u(70),
        now,
        0.9,
    )
    repository.evidence_records[bob_evidence] = EvidenceRecord(
        bob_evidence,
        version_id,
        bob_claim,
        bob_chunk,
        bob_vault,
        "Bob Vault",
        "java/upgrade.md",
        "Upgrade",
        8,
        8,
        "Java 21 is required.",
        u(71),
        now,
        0.8,
    )
    repository.evidence_records[other_evidence] = EvidenceRecord(
        other_evidence,
        version_id,
        other_claim,
        other_chunk,
        bob_vault,
        "Bob Vault",
        "k8s/runtime.md",
        None,
        2,
        2,
        "Kubernetes uses containerd.",
        u(72),
        now,
        0.85,
    )
    repository.candidates[(version_id, alice_chunk)] = RetrievalCandidate(
        alice_chunk,
        version_id,
        alice_vault,
        alice_claim,
        (alice_evidence,),
        bm25=0.95,
        semantic=0.75,
        graph=0.8,
        memory=0.6,
        confidence=0.82,
        interference=0.2,
        conflict_set_id=conflict_id,
    )
    repository.candidates[(version_id, bob_chunk)] = RetrievalCandidate(
        bob_chunk,
        version_id,
        bob_vault,
        bob_claim,
        (bob_evidence,),
        bm25=0.7,
        semantic=0.9,
        graph=0.8,
        memory=0.5,
        confidence=0.74,
        interference=0.3,
        conflict_set_id=conflict_id,
    )
    repository.candidates[(version_id, other_chunk)] = RetrievalCandidate(
        other_chunk,
        version_id,
        bob_vault,
        other_claim,
        (other_evidence,),
        bm25=0.2,
        semantic=0.3,
        graph=0.4,
        memory=0.8,
        confidence=0.9,
        interference=0.1,
    )
    repository.set_rankings(
        version_id,
        "Which Java?",
        fts=(alice_chunk, other_chunk, bob_chunk),
        semantic=(bob_chunk, alice_chunk, other_chunk),
    )
    service = RetrievalService(
        repository,
        llm,
        DeterministicFakeEmbeddingProvider(),
    )
    return SeededRetrieval(
        repository,
        llm,
        service,
        group_id,
        version_id,
        alice_vault,
        bob_vault,
        conflict_id,
        alice_claim,
        bob_claim,
        alice_evidence,
        bob_evidence,
        alice_chunk,
        bob_chunk,
    )
