# Group Brain calculations and deterministic scoring

This document is the normative MVP calculation contract. Implementations must store an explicit `scoring_version` (and the relevant `chunker_version`, `prompt_version`, and model IDs) on every Group Brain version. A formula or normalization change requires a new version string, golden fixtures, and a newly compiled Group version; existing ready versions are never recalculated in place.

Unless a section says otherwise:

- calculations use IEEE 754 double precision internally;
- persisted public metrics are rounded only for presentation, never between stages;
- timestamps are UTC and age is clamped to zero for future-skewed input;
- stable IDs, not database insertion order, resolve the final tie;
- missing signals receive the documented neutral/floor value rather than an invented estimate;
- invalid, non-finite, or out-of-range provider output fails validation or is clamped only where explicitly allowed.

The initial identifiers are illustrative semantic labels and must be centralized constants, for example `chunker-v1`, `confidence-v1`, `activation-v1`, `rerank-v1`, `health-v1`, and `dna-v1`.

## 1. Chunking contract

Markdown parsing preserves document order, heading ancestry, source character/line offsets, and normalized text offsets. Fenced code, tables, lists, and paragraphs are not split gratuitously. A versioned tokenizer determines size.

- target chunk range: 600–900 tokens;
- overlap: at most 120 preceding tokens;
- a structural block over 900 tokens may be split at a sentence/newline boundary, then hard token boundary as a last resort;
- a short final block may be joined to its predecessor if the result is at most 900 tokens;
- overlap text is marked so duplicate extraction cannot count it as independent Evidence;
- chunk IDs are deterministically derived from version/document identity, ordinal, normalized span, and chunker version.

Provenance always points to the exact non-overlap source span supporting a quote. A quote found only inside copied overlap does not create a second independent Evidence item.

## 2. Evidence validity and source independence

Each Evidence item has normalized weights in `[0, 1]`:

- `reliability`: configured/audited source reliability; MVP default `0.5` when no source rule exists;
- `entailment`: extractor/provider support for whether the quote entails or contradicts the Claim;
- `freshness`: time decay defined below;
- `independence`: contribution after mirror/dedup clustering.

Before scoring, the evidence quote must occur in the normalized text of the referenced source span. Provenance must identify Vault revision, path, heading, and line/character or chunk range. Failure discards the Evidence and any Claim left without valid Evidence.

Exact duplicate documents share one `source_cluster_id`. Semantic near-duplicates may share a cluster only when a deterministic threshold and auditable matched spans are recorded. Evidence from the same cluster must not multiply support by simple copying.

For `n` valid Evidence items from the same cluster supporting the same polarity of one Claim, order them by descending raw contribution (`reliability × entailment × freshness`) and then `evidenceId`. The MVP independence allocation is:

```text
independence(first) = 1.0
independence(each additional same-cluster item) = 0.0
```

This strict representative rule makes duplicate-Vault tests unambiguous. Evidence remains visible for provenance, but only the representative contributes Bayesian weight. Evidence from a distinct cluster uses `independence = 1.0`. A future partial-correlation method requires a scoring-version change.

## 3. Freshness

Freshness is calculated relative to the Group version's frozen `compiled_at` reference time, not query time, so immutable metrics remain reproducible. Let `age_days` be non-negative fractional days between the source revision timestamp and `compiled_at`.

```text
freshness(age_days; half_life_days) = 2 ^ (-age_days / half_life_days)
```

The MVP default half-life is 365 days unless a Group-wide documented domain profile chooses another positive value before compilation. Query responses may separately display current wall-clock age, but must not silently substitute it into persisted Claim confidence or health.

## 4. Bayesian Claim Confidence

For each valid Evidence item `e`:

```text
wₑ = reliabilityₑ × entailmentₑ × freshnessₑ × independenceₑ
```

Let `S` be Evidence classified as supporting the Claim and `C` Evidence classified as contradicting it. The Beta prior is `Beta(1, 1)`:

```text
α = 1 + Σ(e ∈ S) wₑ
β = 1 + Σ(e ∈ C) wₑ
confidence = α / (α + β)
```

Properties and validation rules:

- the confidence range is `(0, 1)` and no-evidence theoretical prior is `0.5`;
- a public Claim must have at least one valid supporting Evidence item even though the formula defines a prior;
- contradicting Evidence is attached through conflict analysis and contributes to `β` without being deleted;
- support/contradiction classification must be versioned and auditable;
- multiple occurrences from the same source span are deduplicated before `S`/`C`;
- usage and popularity never alter `α`, `β`, or immutable confidence.

Example: two independent supports with weights `0.72` and `0.45`, and one contradiction with weight `0.60`, produce `α=2.17`, `β=1.60`, confidence `2.17/3.77 ≈ 0.5756`.

## 5. Conflict grouping and interference

Claims enter the same `ConflictSet` when their canonical subject and predicate match and their normalized objects are incompatible under the versioned relation-specific comparator. Different Java major-version requirements, mutually exclusive boolean values, or disjoint bounded ranges are examples. Merely different wording or compatible specificity is not automatically a conflict.

All incompatible Claim members remain in the set with their supporting and contradicting Evidence. Retrieval that selects one member forces at least the highest-ranked allowed member of every opposing object cluster into the candidate set, even if this replaces the lowest non-forced candidate after the normal top-40 cut.

For reranking, `Interferenceᵢ ∈ [0,1]` measures unresolved competition local to candidate `i`:

```text
opposing_massᵢ = Σ confidenceⱼ for allowed opposing claims j in i's ConflictSet
all_massᵢ      = confidenceᵢ + opposing_massᵢ
Interferenceᵢ  = opposing_massᵢ / all_massᵢ       when all_massᵢ > 0
                 0                                 otherwise
```

Conflict display is not driven by an arbitrary confidence winner. The answer must state the material alternatives and cite both sides.

## 6. Base-level Memory Activation

Memory activation models repeated valid access to a knowledge node using append-only `UsageEvent`s. It affects retrieval order only. For node `i` at query time `t`, with eligible event times `tᵢᵣ` strictly before or equal to `t`:

```text
Bᵢ(t) = ln Σᵣ ((age_days(t, tᵢᵣ) + 1) ^ -0.5)
```

If there are no eligible events, the raw activation is defined as `0`. The `+1` prevents a singularity for a current event. Events are accepted only after a successfully served, authorized query/snippet action and include Group, pinned version, policy epoch, principal scope, event kind, and co-activated node IDs. Rejected/revoked-policy queries do not append learning events.

Raw `Bᵢ` may be negative or positive. It is min-max normalized inside the current rerank candidate set according to section 9. A future frequency cap or event-kind weight requires an activation-version change.

## 7. Spreading Activation

Build a directed weighted graph for the pinned Group version. Edge weights are non-negative and row-normalized into transition matrix `P`; dangling rows have no outgoing contribution rather than a self-loop. Let `s_q` be the non-negative semantic seed over candidate/neighbor nodes, normalized to sum to 1. Initialize `a⁰ = s_q`, then run exactly three iterations:

```text
aᵏ⁺¹ = 0.65 s_q + 0.35 Pᵀ aᵏ,  for k = 0, 1, 2
GraphRaw = a³
```

After each iteration, clamp negligible negative floating error to zero. Graph retrieval may traverse nodes outside the final chunk candidate list, but only allowed nodes from the pinned version participate and only candidate-aligned scores enter reranking. If no semantic seed exists, graph signal is zero for all candidates.

## 8. Limited Synaptic Plasticity

Plasticity derives a query-time graph bonus from co-activation in successful `UsageEvent`s. It does not mutate immutable base graph edges or Claim confidence. For an eligible co-activation event `u` between nodes `i,j`:

```text
decayᵤ(t) = 2 ^ (-age_days(t, event_timeᵤ) / 30)
coactivationᵢⱼ(t) = Σᵤ decayᵤ(t)
```

Within the current query graph, normalize co-activation using the min-max rule. The effective transition edge is formed from a per-request copy:

```text
plastic_bonusᵢⱼ = min(0.10, 0.10 × normalized_coactivationᵢⱼ)
effective_raw_edgeᵢⱼ = base_edgeᵢⱼ + plastic_bonusᵢⱼ
```

Then row-normalize effective edges to form `P`. Thus a learned edge receives at most `0.10` additive signal before row normalization. Policy-denied/version-incompatible events and nodes are filtered before aggregation. Events are append-only; correction is an explicit tombstone/audit event interpreted by the versioned aggregator, not an update in place.

## 9. Candidate normalization

Retrieval signals must be normalized within the candidate set for this request, after policy filtering and conflict forcing. For a higher-is-better raw signal `xᵢ`:

```text
norm(xᵢ) = (xᵢ - min(x)) / (max(x) - min(x)), if max(x) > min(x)
           0.5,                                  if all values are equal and present
           0.0,                                  if signal is missing for candidate i
```

When an engine does not return a candidate, its engine-native score is missing; native scores from different engines are never directly combined. The normalized lexical and semantic values used below come from their respective PostgreSQL baseline scoring (or a future explicitly compatible scoring version), not an average of arbitrary MCP native scores.

For lower-is-better measures, convert to a higher-is-better value before normalization with a versioned monotonic transform. Reject NaN/infinity. Clamp only small numerical excursions to `[0,1]`; material out-of-range values are validation errors.

## 10. Reciprocal Rank Fusion

Obtain ordered lists from PostgreSQL FTS, pgvector, and each healthy MCP engine. Each adapter returns stable `rank` starting at 1 plus diagnostic native score/kind; only rank is portable across engines.

```text
RRF(i) = Σ(engine e returning i) 1 / (60 + rankₑ(i))
```

Within an engine, equal native scores are ordered by `chunkId` before ranks are assigned. Sort all fused candidates by descending `RRF`, then ascending `chunkId`, retain 40, and add forced opposing conflict candidates as described above. Record contributing engines/ranks and degraded engines in `scoreBreakdown`.

## 11. Final retrieval rerank

For each policy-allowed candidate `i`, calculate normalized signals:

- `BM25ᵢ`: PostgreSQL lexical relevance;
- `Semanticᵢ`: external-embedding/pgvector similarity transformed to higher-is-better;
- `Graphᵢ`: three-step spreading activation;
- `Memoryᵢ`: base-level memory activation;
- `Confidenceᵢ`: Claim confidence (chunk aggregate uses maximum supported Claim confidence; `0.5` for a valid evidence-only chunk without a Claim);
- `Interferenceᵢ`: opposing conflict mass.

```text
Rᵢ =
  0.25 BM25ᵢ
+ 0.35 Semanticᵢ
+ 0.15 Graphᵢ
+ 0.10 Memoryᵢ
+ 0.15 Confidenceᵢ
- 0.10 Interferenceᵢ
```

Sort by descending `Rᵢ`, then descending `RRF(i)`, then ascending `chunkId`. Do not renormalize the final score. Preserve raw and normalized component values in query diagnostics. Conflict-forced candidates remain marked and cannot be removed solely for a low rerank score; context assembly uses a versioned token budget and deterministic order.

## 12. Group Brain Health

Health components are calculated for the frozen version and constrained to `[0,1]`:

### Provenance completeness

```text
valid_public_evidence / all_public_evidence_expected
```

Evidence is valid only when revision, path, heading (nullable only when truly absent), span, source checksum, and verified quote are complete. If the denominator is zero, the component is `0`.

### Extraction coverage

```text
eligible_non_overlap_source_tokens_represented_by_valid_chunks_and_extraction
-------------------------------------------------------------------------
eligible_source_tokens
```

Count source tokens once despite overlap. With zero eligible tokens, use `0`.

### Independent source diversity

Use normalized Shannon entropy across independent source clusters that contribute valid Evidence:

```text
H = -Σ p_c ln(p_c)
diversity = H / ln(number_of_contributing_clusters), for cluster count > 1
            1.0,                                  for cluster count = 1
            0.0,                                  for cluster count = 0
```

The single-cluster value describes distribution evenness, not breadth; UI also displays the absolute cluster count to avoid implying broad corroboration.

### Freshness

Evidence-weighted mean of the section 3 freshness values, using `reliability × entailment × independence` as the weight. If total weight is zero, use `0`.

### Consistency

```text
consistency = 1 - (confidence-weighted claims in unresolved ConflictSets
                   / confidence-weighted eligible claims)
```

Count each Claim once. If there are no eligible Claims, use `0`. Clamp floating error to `[0,1]`.

### Composite

```text
health =
  0.25 provenance_completeness
+ 0.20 extraction_coverage
+ 0.20 independent_source_diversity
+ 0.15 freshness
+ 0.20 consistency
```

Health communicates corpus condition, not factual certainty. The UI must show components alongside the composite.

## 13. Knowledge DNA

Knowledge DNA is a versioned profile, not a single score:

```text
{
  topTopics[up to 12]: [{topicId, label, share}],
  entityTypeDistribution: [{type, share}],
  sourceDiversity: {clusterCount, normalizedEntropy},
  freshness: {mean, ageBuckets},
  conflictRatio
}
```

- Topic share uses non-overlap eligible chunk token mass assigned by the versioned topic classifier. A chunk split across topics distributes total mass so shares sum to 1. Select by descending share then stable `topicId`; combine remaining mass as `other` for presentation.
- Entity type distribution counts unique canonical Entity IDs, not mentions. Sort types by stable type name.
- Source diversity uses the same independent clusters as health.
- Freshness reports weighted mean plus fixed age buckets (`≤30d`, `31–90d`, `91–365d`, `>365d`) relative to `compiled_at`.
- `conflictRatio = claims in unresolved ConflictSets / eligible claims`, or `0` with no eligible Claims.

All shares use unrounded values for validation and should sum to `1 ± 1e-9` where a non-empty distribution applies.

## 14. Citation and answer confidence

A generated answer is parsed into paragraphs. A paragraph containing a factual assertion must contain at least one citation ID. Every cited Evidence must:

- belong to the pinned Group version;
- remain allowed by the final policy epoch check;
- have been present in the validated retrieval/context set;
- contain the served snippet/quote in its referenced source span;
- support or explicitly contradict the paragraph according to the citation validator.

Unknown, duplicate-only, fabricated, cross-version, provenance-incomplete, or policy-denied citations invalidate the paragraph. The MVP rejects the answer (or deterministically removes only a clearly non-factual uncited paragraph under a documented prompt contract) rather than inventing a citation.

Overall answer confidence is the evidence-weighted mean of cited Claim confidences after independence filtering, reduced by the maximum cited conflict interference, and clamped to `[0,1]`:

```text
base = Σ(cited claim confidence × cited independent evidence weight)
       / Σ(cited independent evidence weight)
answer_confidence = clamp(base × (1 - max_cited_interference), 0, 1)
```

If the denominator is zero, generation must fail citation validation; it does not return confidence `0` with an unsupported answer.

## 15. Golden-test requirements

Release-blocking fixtures must cover:

- exact numerical confidence with support and contradiction;
- duplicate source clusters contributing weight once;
- freshness at 0, one half-life, and future clock skew;
- memory with zero, one, and multiple events;
- exactly three spreading iterations and a dangling node;
- plastic bonus capped at 0.10 and policy-filtered events;
- equal-signal normalization and missing engine signals;
- RRF rank/tie behavior and deterministic top-40 cutoff;
- final rerank ordering by score, RRF, then `chunkId`;
- forced two-sided Java 17/Java 21 conflict inclusion;
- health/DNA empty corpus, one source, duplicates, stale data, and conflict-heavy data;
- invalid quote/citation rejection and version/policy mismatch.
