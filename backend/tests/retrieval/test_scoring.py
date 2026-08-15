from __future__ import annotations

import uuid

import pytest

from app.retrieval.domain import RetrievalCandidate
from app.retrieval.scoring import reciprocal_rank_fusion, rerank_candidates


def u(value: int) -> uuid.UUID:
    return uuid.UUID(int=value)


def candidate(chunk: int, **signals: float) -> RetrievalCandidate:
    return RetrievalCandidate(
        chunk_id=u(chunk),
        version_id=u(1),
        vault_id=u(2),
        claim_id=u(chunk + 100),
        evidence_ids=(u(chunk + 200),),
        **signals,
    )


def test_rrf_uses_rank_only_deduplicates_and_keeps_40() -> None:
    first = tuple(u(index) for index in range(1, 51))
    second = (u(2), u(2), u(1))
    fused = reciprocal_rank_fusion((first, second))

    assert len(fused) == 40
    scores = dict(fused)
    assert scores[u(2)] == pytest.approx(1 / 62 + 1 / 61)
    assert scores[u(1)] == pytest.approx(1 / 61 + 1 / 63)
    assert [item for item, _ in fused[:2]] == [u(2), u(1)]


def test_rerank_normalizes_each_signal_and_uses_exact_formula() -> None:
    left = candidate(
        1,
        bm25=1,
        semantic=0,
        graph=1,
        memory=0,
        confidence=1,
        interference=0,
    )
    right = candidate(
        2,
        bm25=0,
        semantic=1,
        graph=0,
        memory=1,
        confidence=0,
        interference=1,
    )
    ranked = rerank_candidates((right, left), {left.chunk_id: 0.01, right.chunk_id: 0.02})

    assert ranked[0].candidate.chunk_id == left.chunk_id
    assert ranked[0].score == pytest.approx(0.25 + 0.15 + 0.15)
    assert ranked[1].score == pytest.approx(0.35 + 0.10 - 0.10)


def test_ties_break_by_rrf_then_chunk_id() -> None:
    first = candidate(1, bm25=1)
    second = candidate(2, bm25=1)
    by_rrf = rerank_candidates((first, second), {first.chunk_id: 0.1, second.chunk_id: 0.2})
    by_id = rerank_candidates((second, first), {first.chunk_id: 0.2, second.chunk_id: 0.2})

    assert by_rrf[0].candidate.chunk_id == second.chunk_id
    assert by_id[0].candidate.chunk_id == first.chunk_id
