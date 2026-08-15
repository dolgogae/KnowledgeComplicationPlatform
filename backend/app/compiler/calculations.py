from __future__ import annotations

import math
import uuid
from collections import Counter, defaultdict
from collections.abc import Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from app.compiler.domain import EvidencePolarity, EvidenceRecord, ensure_finite_probability

SECONDS_PER_DAY = 86_400


def age_days(reference: datetime, timestamp: datetime) -> float:
    if reference.tzinfo is None or timestamp.tzinfo is None:
        raise ValueError("calculation timestamps must be timezone-aware")
    return max(0.0, (reference - timestamp).total_seconds() / SECONDS_PER_DAY)


def freshness(reference: datetime, source_time: datetime, half_life_days: float = 365) -> float:
    if half_life_days <= 0 or not math.isfinite(half_life_days):
        raise ValueError("half_life_days must be finite and positive")
    return 2 ** (-age_days(reference, source_time) / half_life_days)


@dataclass(frozen=True, slots=True)
class BayesianConfidence:
    alpha: float
    beta: float
    confidence: float


def bayesian_confidence(evidence: Iterable[EvidenceRecord]) -> BayesianConfidence:
    support = 0.0
    contradiction = 0.0
    for item in evidence:
        ensure_finite_probability(item.reliability, "reliability")
        ensure_finite_probability(item.entailment, "entailment")
        ensure_finite_probability(item.freshness, "freshness")
        ensure_finite_probability(item.independence, "independence")
        if item.stance == EvidencePolarity.SUPPORTS:
            support += item.weight
        else:
            contradiction += item.weight
    alpha = 1.0 + support
    beta = 1.0 + contradiction
    return BayesianConfidence(alpha, beta, alpha / (alpha + beta))


def memory_activation(reference: datetime, event_times: Iterable[datetime]) -> float:
    contributions = [
        (age_days(reference, event_time) + 1) ** -0.5
        for event_time in event_times
        if event_time <= reference
    ]
    return math.log(sum(contributions)) if contributions else 0.0


def normalize_candidates[Key: Hashable](
    values: Mapping[Key, float | None],
) -> dict[Key, float]:
    present: dict[Key, float] = {}
    for key, value in values.items():
        if value is None:
            continue
        if not math.isfinite(value):
            raise ValueError("candidate signals must be finite")
        present[key] = value
    if not present:
        return {key: 0.0 for key in values}
    low = min(present.values())
    high = max(present.values())
    if high == low:
        return {key: 0.5 if key in present else 0.0 for key in values}
    return {
        key: (value - low) / (high - low) if value is not None else 0.0
        for key, value in values.items()
    }


@dataclass(frozen=True, slots=True)
class CoactivationEvent:
    source_id: uuid.UUID
    target_id: uuid.UUID
    occurred_at: datetime
    weight: float = 1.0
    allowed: bool = True


def plasticized_edges(
    base_edges: Mapping[tuple[uuid.UUID, uuid.UUID], float],
    events: Iterable[CoactivationEvent],
    reference: datetime,
    allowed_nodes: frozenset[uuid.UUID],
) -> dict[tuple[uuid.UUID, uuid.UUID], float]:
    coactivation: defaultdict[tuple[uuid.UUID, uuid.UUID], float] = defaultdict(float)
    for event in events:
        if (
            not event.allowed
            or event.source_id not in allowed_nodes
            or event.target_id not in allowed_nodes
            or event.occurred_at > reference
        ):
            continue
        if event.weight <= 0 or not math.isfinite(event.weight):
            raise ValueError("coactivation event weight must be finite and positive")
        pair = (event.source_id, event.target_id)
        coactivation[pair] += event.weight * 2 ** (-age_days(reference, event.occurred_at) / 30)

    pairs = set(base_edges) | set(coactivation)
    normalized = normalize_candidates({pair: coactivation.get(pair) for pair in pairs})
    return {
        pair: base_edges.get(pair, 0.0) + min(0.10, 0.10 * normalized[pair])
        for pair in pairs
        if pair[0] in allowed_nodes and pair[1] in allowed_nodes
    }


def spreading_activation(
    nodes: Sequence[uuid.UUID],
    raw_edges: Mapping[tuple[uuid.UUID, uuid.UUID], float],
    semantic_seed: Mapping[uuid.UUID, float],
    iterations: int = 3,
) -> dict[uuid.UUID, float]:
    if iterations != 3:
        raise ValueError("activation-v1 requires exactly three iterations")
    ordered = tuple(sorted(set(nodes), key=str))
    if any(not math.isfinite(value) or value < 0 for value in semantic_seed.values()):
        raise ValueError("semantic seeds must be finite and non-negative")
    seed_total = sum(semantic_seed.get(node, 0.0) for node in ordered)
    if seed_total == 0:
        return {node: 0.0 for node in ordered}
    seed = {node: semantic_seed.get(node, 0.0) / seed_total for node in ordered}

    outgoing: defaultdict[uuid.UUID, list[tuple[uuid.UUID, float]]] = defaultdict(list)
    for (source, target), weight in raw_edges.items():
        if source not in seed or target not in seed:
            continue
        if not math.isfinite(weight) or weight < 0:
            raise ValueError("graph weights must be finite and non-negative")
        if weight:
            outgoing[source].append((target, weight))

    transition: dict[uuid.UUID, tuple[tuple[uuid.UUID, float], ...]] = {}
    for source, targets in outgoing.items():
        total = sum(weight for _, weight in targets)
        transition[source] = tuple((target, weight / total) for target, weight in targets)

    activation = dict(seed)
    for _ in range(3):
        propagated = {node: 0.0 for node in ordered}
        for source, transition_targets in transition.items():
            for target, probability in transition_targets:
                propagated[target] += probability * activation[source]
        activation = {
            node: max(0.0, 0.65 * seed[node] + 0.35 * propagated[node]) for node in ordered
        }
    return activation


def normalized_shannon(cluster_weights: Mapping[str, float]) -> float:
    positive = [weight for weight in cluster_weights.values() if weight > 0]
    if not positive:
        return 0.0
    if len(positive) == 1:
        return 1.0
    total = sum(positive)
    entropy = -sum((weight / total) * math.log(weight / total) for weight in positive)
    return entropy / math.log(len(positive))


def weighted_mean(values: Iterable[tuple[float, float]]) -> float:
    pairs = tuple(values)
    total_weight = sum(weight for _, weight in pairs)
    if total_weight == 0:
        return 0.0
    return sum(value * weight for value, weight in pairs) / total_weight


def health_score(
    *,
    provenance_completeness: float,
    extraction_coverage: float,
    source_diversity: float,
    freshness_score: float,
    consistency: float,
) -> float:
    values = (
        provenance_completeness,
        extraction_coverage,
        source_diversity,
        freshness_score,
        consistency,
    )
    if any(not math.isfinite(value) or not 0 <= value <= 1 for value in values):
        raise ValueError("health inputs must be finite probabilities")
    return (
        0.25 * provenance_completeness
        + 0.20 * extraction_coverage
        + 0.20 * source_diversity
        + 0.15 * freshness_score
        + 0.20 * consistency
    )


def distribution(values: Iterable[str]) -> tuple[tuple[str, float], ...]:
    counts = Counter(values)
    total = sum(counts.values())
    if not total:
        return ()
    return tuple((key, counts[key] / total) for key in sorted(counts))
