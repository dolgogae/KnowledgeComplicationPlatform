from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence

from app.retrieval.domain import RankedCandidate, RetrievalCandidate

RRF_K = 60
RRF_LIMIT = 40


def reciprocal_rank_fusion(
    ranked_sources: Sequence[Sequence[uuid.UUID]],
    *,
    k: int = RRF_K,
    limit: int = RRF_LIMIT,
) -> tuple[tuple[uuid.UUID, float], ...]:
    scores: dict[uuid.UUID, float] = {}
    for source in ranked_sources:
        seen: set[uuid.UUID] = set()
        for rank, chunk_id in enumerate(source, start=1):
            if chunk_id in seen:
                continue
            seen.add(chunk_id)
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (k + rank)
    ordered = sorted(scores.items(), key=lambda item: (-item[1], item[0].bytes))
    return tuple(ordered[:limit])


def _normalize(values: Mapping[uuid.UUID, float]) -> dict[uuid.UUID, float]:
    if not values:
        return {}
    minimum = min(values.values())
    maximum = max(values.values())
    if maximum == minimum:
        fill = 1.0 if maximum > 0 else 0.0
        return {key: fill for key in values}
    scale = maximum - minimum
    return {key: (value - minimum) / scale for key, value in values.items()}


def rerank_candidates(
    candidates: Sequence[RetrievalCandidate],
    rrf_scores: Mapping[uuid.UUID, float],
) -> tuple[RankedCandidate, ...]:
    unique = {candidate.chunk_id: candidate for candidate in candidates}
    bm25 = _normalize({key: item.bm25 for key, item in unique.items()})
    semantic = _normalize({key: item.semantic for key, item in unique.items()})
    graph = _normalize({key: item.graph for key, item in unique.items()})
    memory = _normalize({key: item.memory for key, item in unique.items()})
    confidence = _normalize({key: item.confidence for key, item in unique.items()})
    interference = _normalize({key: item.interference for key, item in unique.items()})
    ranked: list[RankedCandidate] = []
    for chunk_id, candidate in unique.items():
        score = (
            0.25 * bm25[chunk_id]
            + 0.35 * semantic[chunk_id]
            + 0.15 * graph[chunk_id]
            + 0.10 * memory[chunk_id]
            + 0.15 * confidence[chunk_id]
            - 0.10 * interference[chunk_id]
        )
        ranked.append(
            RankedCandidate(
                candidate=candidate,
                rrf=rrf_scores.get(chunk_id, 0.0),
                score=score,
                bm25=bm25[chunk_id],
                semantic=semantic[chunk_id],
                graph=graph[chunk_id],
                memory=memory[chunk_id],
                confidence=confidence[chunk_id],
                interference=interference[chunk_id],
            )
        )
    return tuple(
        sorted(
            ranked,
            key=lambda item: (
                -item.score,
                -item.rrf,
                item.candidate.chunk_id.bytes,
            ),
        )
    )
