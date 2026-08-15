from __future__ import annotations

import math
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from app.compiler.calculations import (
    CoactivationEvent,
    bayesian_confidence,
    freshness,
    health_score,
    memory_activation,
    normalize_candidates,
    plasticized_edges,
    spreading_activation,
)
from app.compiler.domain import EvidencePolarity, EvidenceRecord

NOW = datetime(2026, 8, 15, tzinfo=UTC)


def evidence(identifier: int, stance: EvidencePolarity, weight: float) -> EvidenceRecord:
    item_id = uuid.UUID(int=identifier)
    return EvidenceRecord(
        id=item_id,
        claim_id=uuid.UUID(int=100),
        chunk_id=uuid.UUID(int=identifier + 200),
        grant_id=uuid.UUID(int=identifier + 300),
        vault_source_id=uuid.UUID(int=identifier + 400),
        vault_alias="Fixture",
        vault_revision_id=uuid.UUID(int=identifier + 500),
        revision_at=NOW,
        path="fixture.md",
        heading="Fixture",
        line_start=1,
        line_end=1,
        quote="fixture",
        quote_sha256="0" * 64,
        source_checksum="1" * 64,
        source_cluster_id=str(identifier),
        stance=stance,
        reliability=weight,
        entailment=1,
        freshness=1,
        independence=1,
        verified_quote=True,
    )


def test_confidence_golden_vector_support_and_contradiction() -> None:
    score = bayesian_confidence(
        (
            evidence(1, EvidencePolarity.SUPPORTS, 0.72),
            evidence(2, EvidencePolarity.SUPPORTS, 0.45),
            evidence(3, EvidencePolarity.CONTRADICTS, 0.60),
        )
    )

    assert score.alpha == pytest.approx(2.17)
    assert score.beta == pytest.approx(1.60)
    assert score.confidence == pytest.approx(2.17 / 3.77)


def test_freshness_memory_and_equal_normalization_golden_vectors() -> None:
    assert freshness(NOW, NOW) == 1
    assert freshness(NOW, NOW - timedelta(days=365)) == pytest.approx(0.5)
    assert freshness(NOW, NOW + timedelta(days=2)) == 1
    assert memory_activation(NOW, ()) == 0
    assert memory_activation(NOW, (NOW,)) == 0
    assert memory_activation(NOW, (NOW, NOW - timedelta(days=3))) == pytest.approx(math.log(1.5))
    assert normalize_candidates({"a": 7.0, "b": 7.0, "missing": None}) == {
        "a": 0.5,
        "b": 0.5,
        "missing": 0.0,
    }


def test_spreading_activation_is_exactly_three_steps_with_dangling_node() -> None:
    first, second, dangling = uuid.UUID(int=1), uuid.UUID(int=2), uuid.UUID(int=3)
    result = spreading_activation(
        (first, second, dangling),
        {(first, second): 1.0},
        {first: 1.0},
    )

    assert result[first] == pytest.approx(0.65)
    assert result[second] == pytest.approx(0.2275)
    assert result[dangling] == 0
    with pytest.raises(ValueError, match="exactly three"):
        spreading_activation((first,), {}, {first: 1}, iterations=2)


def test_plasticity_decays_caps_and_filters_denied_events() -> None:
    first, second, third = uuid.UUID(int=1), uuid.UUID(int=2), uuid.UUID(int=3)
    events = (
        CoactivationEvent(first, second, NOW),
        CoactivationEvent(first, second, NOW - timedelta(days=30)),
        CoactivationEvent(first, third, NOW - timedelta(days=30)),
        CoactivationEvent(first, third, NOW, allowed=False),
    )
    result = plasticized_edges(
        {(first, second): 0.4, (first, third): 0.4},
        events,
        NOW,
        frozenset({first, second, third}),
    )

    assert result[first, second] == pytest.approx(0.5)
    assert result[first, third] == pytest.approx(0.4)
    assert max(result[pair] - 0.4 for pair in result) <= 0.10


def test_health_composite_golden_vector() -> None:
    assert health_score(
        provenance_completeness=0.8,
        extraction_coverage=0.7,
        source_diversity=0.6,
        freshness_score=0.5,
        consistency=0.4,
    ) == pytest.approx(0.615)


def test_usage_does_not_change_bayesian_confidence() -> None:
    original = evidence(9, EvidencePolarity.SUPPORTS, 0.8)
    before = bayesian_confidence((original,))
    after = bayesian_confidence((replace(original),))
    assert before == after
