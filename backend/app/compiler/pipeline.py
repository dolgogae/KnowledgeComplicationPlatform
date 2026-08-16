from __future__ import annotations

import re
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass, replace

from app.compiler.calculations import (
    age_days,
    bayesian_confidence,
    distribution,
    freshness,
    health_score,
    normalized_shannon,
    weighted_mean,
)
from app.compiler.domain import (
    ChunkRecord,
    ClaimRecord,
    CompiledArtifact,
    CompileInput,
    ConflictSetRecord,
    DocumentRecord,
    EntityRecord,
    EvidencePolarity,
    EvidenceRecord,
    FreshnessProfile,
    GraphEdge,
    HealthRecord,
    KnowledgeDnaRecord,
    KnowledgeTopic,
    RejectedExtraction,
    SourceDiversity,
    canonical_checksum,
    ensure_finite_probability,
    sha256_text,
    stable_uuid,
)
from app.compiler.markdown import (
    chunk_markdown,
    chunk_texts,
    markdown_title,
    normalize_text,
    normalize_with_line_map,
)
from app.compiler.providers import (
    DeterministicFakeEmbeddingProvider,
    DeterministicFakeExtractionProvider,
    EmbeddingProvider,
    ExtractionContext,
    ExtractionProvider,
)


def _canonical_phrase(value: str) -> str:
    normalized = normalize_text(value).casefold().strip(" .,:;!?\"'")
    normalized = re.sub(r"^(?:the|a|an)\s+", "", normalized)
    return normalized


def _canonical_object(value: str) -> str:
    normalized = _canonical_phrase(value)
    java = re.fullmatch(r"java\s*(?:version\s*)?(\d+)", normalized)
    return f"java {java.group(1)}" if java else normalized


def _cosine(left: tuple[float, ...], right: tuple[float, ...]) -> float:
    return sum(a * b for a, b in zip(left, right, strict=True))


def _token_set(value: str) -> frozenset[str]:
    return frozenset(re.findall(r"[\w.-]+", normalize_text(value).casefold()))


def _near_duplicate(
    left_tokens: frozenset[str],
    right_tokens: frozenset[str],
    left_embedding: tuple[float, ...],
    right_embedding: tuple[float, ...],
) -> bool:
    union = left_tokens | right_tokens
    jaccard = len(left_tokens & right_tokens) / len(union) if union else 0.0
    return jaccard >= 0.90 and _cosine(left_embedding, right_embedding) >= 0.985


@dataclass(slots=True)
class _SourceDraft:
    document: DocumentRecord
    content: str
    embedding: tuple[float, ...]


def _assign_source_clusters(drafts: list[_SourceDraft]) -> list[_SourceDraft]:
    parent = list(range(len(drafts)))
    token_sets = tuple(_token_set(draft.content) for draft in drafts)

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(left: int, right: int) -> None:
        left_root = find(left)
        right_root = find(right)
        if left_root != right_root:
            parent[max(left_root, right_root)] = min(left_root, right_root)

    for left in range(len(drafts)):
        for right in range(left + 1, len(drafts)):
            exact = (
                drafts[left].document.normalized_content_sha256
                == drafts[right].document.normalized_content_sha256
            )
            semantic = _near_duplicate(
                token_sets[left],
                token_sets[right],
                drafts[left].embedding,
                drafts[right].embedding,
            )
            if exact or semantic:
                union(left, right)

    members: defaultdict[int, list[int]] = defaultdict(list)
    for index in range(len(drafts)):
        members[find(index)].append(index)
    for indices in members.values():
        representative = min(drafts[index].document.normalized_content_sha256 for index in indices)
        cluster_id = sha256_text(f"source-cluster-v1\x1f{representative}")
        for index in indices:
            drafts[index].document = replace(drafts[index].document, source_cluster_id=cluster_id)
    return drafts


def _objects_conflict(left: str, right: str) -> bool:
    if left == right:
        return False
    java_left = re.fullmatch(r"java (\d+)", left)
    java_right = re.fullmatch(r"java (\d+)", right)
    if java_left and java_right:
        return java_left.group(1) != java_right.group(1)
    if {left, right} <= {"true", "false", "yes", "no"}:
        return True
    number_left = re.fullmatch(r"(?:version\s*)?(\d+(?:\.\d+)*)", left)
    number_right = re.fullmatch(r"(?:version\s*)?(\d+(?:\.\d+)*)", right)
    if number_left and number_right:
        return number_left.group(1) != number_right.group(1)
    return left == f"not {right}" or right == f"not {left}"


class KnowledgeCompiler:
    """Pure, deterministic canonical knowledge compiler."""

    def __init__(
        self,
        embedding_provider: EmbeddingProvider | None = None,
        extraction_provider: ExtractionProvider | None = None,
    ) -> None:
        self.embedding_provider = embedding_provider or DeterministicFakeEmbeddingProvider()
        self.extraction_provider = extraction_provider or DeterministicFakeExtractionProvider()

    @property
    def model_ids(self) -> tuple[tuple[str, str], ...]:
        return (
            ("embedding", self.embedding_provider.model_id),
            ("extraction", self.extraction_provider.model_id),
        )

    def compile(self, version_id: uuid.UUID, source: CompileInput) -> CompiledArtifact:
        source_drafts = self._documents(version_id, source)
        documents = tuple(
            sorted((draft.document for draft in source_drafts), key=lambda item: str(item.id))
        )
        document_by_id = {document.id: document for document in documents}
        all_chunk_texts = tuple(
            text for draft in source_drafts for text in chunk_texts(draft.content)
        )
        chunk_vectors = self.embedding_provider.embed(all_chunk_texts)
        embedding_by_text = dict(zip(all_chunk_texts, chunk_vectors, strict=True))
        chunks = tuple(
            chunk
            for draft in source_drafts
            for chunk in chunk_markdown(
                version_id=version_id,
                document_id=draft.document.id,
                markdown=draft.content,
                embedding_by_text=embedding_by_text,
                chunker_version=source.chunker_version,
            )
        )
        chunks = tuple(sorted(chunks, key=lambda item: str(item.id)))

        entities: dict[str, EntityRecord] = {}
        claims: dict[str, ClaimRecord] = {}
        evidence: list[EvidenceRecord] = []
        rejected: list[RejectedExtraction] = []
        expected_extractions = 0

        grant_by_id = {grant.grant_id: grant for grant in source.grants}
        for chunk in chunks:
            document = document_by_id[chunk.document_id]
            grant = grant_by_id[document.grant_id]
            context = ExtractionContext(
                path=document.path,
                heading=chunk.heading,
                content=chunk.content,
                source_text=chunk.source_text,
            )
            for extracted in self.extraction_provider.extract(context):
                expected_extractions += 1
                try:
                    entailment = ensure_finite_probability(extracted.entailment, "entailment")
                except ValueError:
                    rejected.append(
                        RejectedExtraction(
                            chunk.id, document.path, extracted.quote, "INVALID_WEIGHT"
                        )
                    )
                    continue
                located = normalize_with_line_map(chunk.source_text, chunk.line_start).locate(
                    extracted.quote
                )
                if located is None:
                    rejected.append(
                        RejectedExtraction(
                            chunk.id, document.path, extracted.quote, "QUOTE_NOT_FOUND"
                        )
                    )
                    continue

                subject = normalize_text(extracted.subject)
                predicate = _canonical_phrase(extracted.predicate)
                normalized_subject = _canonical_phrase(subject)
                normalized_object = _canonical_object(extracted.object)
                entity_key = f"{extracted.entity_type.casefold()}:{normalized_subject}"
                entity_id = stable_uuid("entity", version_id, entity_key)
                entities.setdefault(
                    entity_key,
                    EntityRecord(
                        id=entity_id,
                        canonical_key=entity_key,
                        name=subject,
                        entity_type=extracted.entity_type.casefold(),
                    ),
                )
                claim_key = sha256_text(
                    "\x1f".join((normalized_subject, predicate, normalized_object))
                )
                claim_id = stable_uuid("claim", version_id, claim_key)
                claims.setdefault(
                    claim_key,
                    ClaimRecord(
                        id=claim_id,
                        canonical_key=claim_key,
                        subject_entity_id=entity_id,
                        subject_text=subject,
                        predicate=predicate,
                        object_text=normalize_text(extracted.object),
                        normalized_object=normalized_object,
                        alpha=1,
                        beta=1,
                        confidence=0.5,
                        evidence_ids=(),
                    ),
                )
                quote = normalize_text(extracted.quote)
                evidence_id = stable_uuid(
                    "evidence", claim_id, chunk.id, sha256_text(quote), EvidencePolarity.SUPPORTS
                )
                evidence.append(
                    EvidenceRecord(
                        id=evidence_id,
                        claim_id=claim_id,
                        chunk_id=chunk.id,
                        grant_id=document.grant_id,
                        vault_source_id=document.vault_source_id,
                        vault_alias=document.vault_alias,
                        vault_revision_id=document.revision_id,
                        revision_at=document.revision_at,
                        path=document.path,
                        heading=chunk.heading,
                        line_start=located[0],
                        line_end=located[1],
                        quote=quote,
                        quote_sha256=sha256_text(quote),
                        source_checksum=sha256_text(normalize_text(chunk.source_text)),
                        source_cluster_id=document.source_cluster_id,
                        stance=EvidencePolarity.SUPPORTS,
                        reliability=grant.reliability,
                        entailment=entailment,
                        freshness=freshness(source.compiled_at, grant.revision_at),
                        independence=0,
                        verified_quote=True,
                    )
                )

        evidence = list({item.id: item for item in evidence}.values())
        conflict_sets, conflict_by_claim = self._conflicts(version_id, tuple(claims.values()))
        evidence.extend(self._contradictions(evidence, conflict_sets))
        evidence = self._assign_independence(evidence)
        evidence_by_claim: defaultdict[uuid.UUID, list[EvidenceRecord]] = defaultdict(list)
        for item in evidence:
            evidence_by_claim[item.claim_id].append(item)

        final_claims: list[ClaimRecord] = []
        for claim in claims.values():
            claim_evidence = tuple(evidence_by_claim[claim.id])
            if not any(item.stance == EvidencePolarity.SUPPORTS for item in claim_evidence):
                continue
            score = bayesian_confidence(claim_evidence)
            final_claims.append(
                replace(
                    claim,
                    alpha=score.alpha,
                    beta=score.beta,
                    confidence=score.confidence,
                    evidence_ids=tuple(sorted((item.id for item in claim_evidence), key=str)),
                    conflict_set_id=conflict_by_claim.get(claim.id),
                )
            )
        final_claim_ids = {claim.id for claim in final_claims}
        evidence = [item for item in evidence if item.claim_id in final_claim_ids]
        conflict_sets = tuple(
            conflict
            for conflict in conflict_sets
            if all(claim_id in final_claim_ids for claim_id in conflict.claim_ids)
        )

        entity_records = tuple(sorted(entities.values(), key=lambda item: str(item.id)))
        claim_records = tuple(sorted(final_claims, key=lambda item: str(item.id)))
        evidence_records = tuple(sorted(evidence, key=lambda item: str(item.id)))
        graph = self._graph(claim_records, evidence_records)
        health = self._health(
            chunks,
            claim_records,
            evidence_records,
            conflict_sets,
            expected_extractions,
        )
        dna = self._dna(
            source, chunks, entity_records, claim_records, evidence_records, conflict_sets
        )
        checksums = (
            ("documents", canonical_checksum(documents)),
            ("chunks", canonical_checksum(chunks)),
            ("entities", canonical_checksum(entity_records)),
            ("claims", canonical_checksum(claim_records)),
            ("evidence", canonical_checksum(evidence_records)),
            ("conflicts", canonical_checksum(conflict_sets)),
            ("graph", canonical_checksum(graph)),
            ("knowledge_dna", canonical_checksum(dna)),
            ("health", canonical_checksum(health)),
        )
        return CompiledArtifact(
            version_id=version_id,
            group_id=source.group_id,
            policy_epoch=source.policy_epoch,
            input_checksum=source.input_checksum,
            model_ids=source.model_ids,
            prompt_version=source.prompt_version,
            chunker_version=source.chunker_version,
            scoring_version=source.scoring_version,
            configuration_checksums=source.configuration_checksums,
            documents=documents,
            chunks=chunks,
            entities=entity_records,
            claims=claim_records,
            evidence=evidence_records,
            conflict_sets=conflict_sets,
            graph_edges=graph,
            knowledge_dna=dna,
            health=health,
            rejected_extractions=tuple(sorted(rejected, key=lambda item: str(item.chunk_id))),
            canonical_checksums=checksums,
        )

    def _documents(self, version_id: uuid.UUID, source: CompileInput) -> list[_SourceDraft]:
        files = [(grant, file) for grant in source.grants for file in grant.files]
        embeddings = self.embedding_provider.embed([file.content for _, file in files])
        drafts: list[_SourceDraft] = []
        for (grant, file), embedding in zip(files, embeddings, strict=True):
            document_id = stable_uuid(
                "document", version_id, grant.grant_id, grant.revision_id, file.file_revision_id
            )
            normalized_checksum = sha256_text(normalize_text(file.content))
            document = DocumentRecord(
                id=document_id,
                grant_id=grant.grant_id,
                vault_source_id=grant.vault_source_id,
                vault_alias=grant.vault_alias,
                revision_id=grant.revision_id,
                revision_at=grant.revision_at,
                file_revision_id=file.file_revision_id,
                path=file.path,
                title=markdown_title(file.content),
                content_sha256=file.content_sha256,
                normalized_content_sha256=normalized_checksum,
                source_cluster_id="",
            )
            drafts.append(_SourceDraft(document, file.content, embedding))
        return _assign_source_clusters(drafts)

    @staticmethod
    def _conflicts(
        version_id: uuid.UUID, claims: tuple[ClaimRecord, ...]
    ) -> tuple[tuple[ConflictSetRecord, ...], dict[uuid.UUID, uuid.UUID]]:
        groups: defaultdict[tuple[str, str], list[ClaimRecord]] = defaultdict(list)
        for claim in claims:
            groups[(_canonical_phrase(claim.subject_text), claim.predicate)].append(claim)
        conflicts: list[ConflictSetRecord] = []
        by_claim: dict[uuid.UUID, uuid.UUID] = {}
        for (subject, predicate), candidates in groups.items():
            incompatible = any(
                _objects_conflict(left.normalized_object, right.normalized_object)
                for index, left in enumerate(candidates)
                for right in candidates[index + 1 :]
            )
            if len(candidates) < 2 or not incompatible:
                continue
            conflict_id = stable_uuid("conflict", version_id, subject, predicate)
            claim_ids = tuple(sorted((claim.id for claim in candidates), key=str))
            conflicts.append(ConflictSetRecord(conflict_id, subject, predicate, claim_ids))
            by_claim.update({claim_id: conflict_id for claim_id in claim_ids})
        return tuple(sorted(conflicts, key=lambda item: str(item.id))), by_claim

    @staticmethod
    def _contradictions(
        supporting: list[EvidenceRecord], conflicts: tuple[ConflictSetRecord, ...]
    ) -> list[EvidenceRecord]:
        support_by_claim: defaultdict[uuid.UUID, list[EvidenceRecord]] = defaultdict(list)
        for item in supporting:
            support_by_claim[item.claim_id].append(item)
        contradictions: list[EvidenceRecord] = []
        for conflict in conflicts:
            for target_claim_id in conflict.claim_ids:
                for opposing_claim_id in conflict.claim_ids:
                    if target_claim_id == opposing_claim_id:
                        continue
                    for item in support_by_claim[opposing_claim_id]:
                        contradictions.append(
                            replace(
                                item,
                                id=stable_uuid(
                                    "evidence",
                                    target_claim_id,
                                    item.chunk_id,
                                    item.quote_sha256,
                                    EvidencePolarity.CONTRADICTS,
                                ),
                                claim_id=target_claim_id,
                                stance=EvidencePolarity.CONTRADICTS,
                                independence=0,
                            )
                        )
        return contradictions

    @staticmethod
    def _assign_independence(evidence: list[EvidenceRecord]) -> list[EvidenceRecord]:
        grouped: defaultdict[tuple[uuid.UUID, EvidencePolarity, str], list[EvidenceRecord]] = (
            defaultdict(list)
        )
        for item in evidence:
            grouped[(item.claim_id, item.stance, item.source_cluster_id)].append(item)
        result: list[EvidenceRecord] = []
        for items in grouped.values():
            ordered = sorted(
                items,
                key=lambda item: (
                    -(item.reliability * item.entailment * item.freshness),
                    str(item.id),
                ),
            )
            result.extend(
                replace(item, independence=1.0 if index == 0 else 0.0)
                for index, item in enumerate(ordered)
            )
        return result

    @staticmethod
    def _graph(
        claims: tuple[ClaimRecord, ...], evidence: tuple[EvidenceRecord, ...]
    ) -> tuple[GraphEdge, ...]:
        edges: dict[tuple[uuid.UUID, uuid.UUID, str], GraphEdge] = {}
        for claim in claims:
            for source, target in (
                (claim.subject_entity_id, claim.id),
                (claim.id, claim.subject_entity_id),
            ):
                edge = GraphEdge(source, target, 1.0, "entity_claim")
                edges[(source, target, edge.kind)] = edge
        for item in evidence:
            edge = GraphEdge(item.claim_id, item.chunk_id, max(item.weight, 0.01), "claim_evidence")
            reverse = GraphEdge(
                item.chunk_id, item.claim_id, max(item.weight, 0.01), "evidence_claim"
            )
            edges[(edge.source_id, edge.target_id, edge.kind)] = edge
            edges[(reverse.source_id, reverse.target_id, reverse.kind)] = reverse
        return tuple(
            sorted(
                edges.values(),
                key=lambda item: (str(item.source_id), str(item.target_id), item.kind),
            )
        )

    @staticmethod
    def _health(
        chunks: tuple[ChunkRecord, ...],
        claims: tuple[ClaimRecord, ...],
        evidence: tuple[EvidenceRecord, ...],
        conflicts: tuple[ConflictSetRecord, ...],
        expected_extractions: int,
    ) -> HealthRecord:
        supporting = tuple(item for item in evidence if item.stance == EvidencePolarity.SUPPORTS)
        provenance = (
            min(1.0, sum(item.verified_quote for item in supporting) / expected_extractions)
            if expected_extractions
            else 0.0
        )
        extracted_chunks = {item.chunk_id for item in supporting}
        eligible_tokens = sum(chunk.source_token_count for chunk in chunks)
        represented = sum(
            chunk.source_token_count for chunk in chunks if chunk.id in extracted_chunks
        )
        coverage = represented / eligible_tokens if eligible_tokens else 0.0
        cluster_weights: defaultdict[str, float] = defaultdict(float)
        for item in supporting:
            if item.independence:
                cluster_weights[item.source_cluster_id] += item.weight
        diversity = normalized_shannon(cluster_weights)
        freshness_score = weighted_mean(
            (
                item.freshness,
                item.reliability * item.entailment * item.independence,
            )
            for item in supporting
        )
        conflicting_claims = {claim_id for conflict in conflicts for claim_id in conflict.claim_ids}
        total_confidence = sum(claim.confidence for claim in claims)
        conflicting_confidence = sum(
            claim.confidence for claim in claims if claim.id in conflicting_claims
        )
        consistency = (
            max(0.0, min(1.0, 1 - conflicting_confidence / total_confidence))
            if total_confidence
            else 0.0
        )
        score = health_score(
            provenance_completeness=provenance,
            extraction_coverage=coverage,
            source_diversity=diversity,
            freshness_score=freshness_score,
            consistency=consistency,
        )
        return HealthRecord(provenance, coverage, diversity, freshness_score, consistency, score)

    @staticmethod
    def _dna(
        source: CompileInput,
        chunks: tuple[ChunkRecord, ...],
        entities: tuple[EntityRecord, ...],
        claims: tuple[ClaimRecord, ...],
        evidence: tuple[EvidenceRecord, ...],
        conflicts: tuple[ConflictSetRecord, ...],
    ) -> KnowledgeDnaRecord:
        topic_tokens: Counter[tuple[str, str]] = Counter()
        for chunk in chunks:
            topic_tokens[(chunk.topic_id, chunk.topic_label)] += chunk.source_token_count
        total_topic_tokens = sum(topic_tokens.values())
        ordered_topics = sorted(topic_tokens.items(), key=lambda item: (-item[1], item[0][0]))
        topic_rows: list[KnowledgeTopic] = []
        if len(ordered_topics) <= 12:
            topic_rows = (
                [
                    KnowledgeTopic(topic_id, label, count / total_topic_tokens)
                    for (topic_id, label), count in ordered_topics
                ]
                if total_topic_tokens
                else []
            )
        else:
            for (topic_id, label), count in ordered_topics[:11]:
                topic_rows.append(KnowledgeTopic(topic_id, label, count / total_topic_tokens))
            other_count = sum(count for _, count in ordered_topics[11:])
            topic_rows.append(KnowledgeTopic("other", "Other", other_count / total_topic_tokens))

        supporting = tuple(
            item
            for item in evidence
            if item.stance == EvidencePolarity.SUPPORTS and item.independence > 0
        )
        cluster_weights: defaultdict[str, float] = defaultdict(float)
        for item in supporting:
            cluster_weights[item.source_cluster_id] += item.weight
        freshness_mean = weighted_mean(
            (item.freshness, item.reliability * item.entailment * item.independence)
            for item in supporting
        )
        bucket_weights: defaultdict[str, float] = defaultdict(float)
        for item in supporting:
            days = age_days(source.compiled_at, item.revision_at)
            bucket = (
                "≤30d"
                if days <= 30
                else "31–90d"
                if days <= 90
                else "91–365d"
                if days <= 365
                else ">365d"
            )
            bucket_weights[bucket] += item.weight
        bucket_total = sum(bucket_weights.values())
        age_buckets = tuple(
            (label, bucket_weights[label] / bucket_total if bucket_total else 0.0)
            for label in ("≤30d", "31–90d", "91–365d", ">365d")
        )
        conflicting = {claim_id for conflict in conflicts for claim_id in conflict.claim_ids}
        return KnowledgeDnaRecord(
            top_topics=tuple(topic_rows),
            entity_type_distribution=distribution(entity.entity_type for entity in entities),
            source_diversity=SourceDiversity(
                len(cluster_weights), normalized_shannon(cluster_weights)
            ),
            freshness=FreshnessProfile(freshness_mean, age_buckets),
            conflict_ratio=len(conflicting) / len(claims) if claims else 0.0,
        )
