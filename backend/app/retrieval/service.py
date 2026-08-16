from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Iterable, Sequence

from app.retrieval.domain import (
    ClaimRecord,
    EvidenceRecord,
    ExplorerBundle,
    GeneratedParagraph,
    LlmContext,
    McpCandidate,
    QueryPin,
    RankedCandidate,
    RetrievalCandidate,
    SuccessfulQueryRecord,
)
from app.retrieval.errors import BaselineUnavailable, RetrievalError, not_found, version_gone
from app.retrieval.mcp import AdapterMcpSearchSource, McpSearchAdapter, McpSearchSource
from app.retrieval.providers import EmbeddingProvider, LlmProvider, ProviderError
from app.retrieval.repository import RetrievalRepository
from app.retrieval.scoring import RRF_LIMIT, reciprocal_rank_fusion, rerank_candidates
from app.schemas.common import ErrorCode
from app.schemas.group import KnowledgeDna, KnowledgeTopic
from app.schemas.knowledge import (
    AnswerParagraph,
    BrainHealth,
    CitationView,
    ConflictView,
    EvidenceSnippet,
    ExplorerClaim,
    ExplorerEntity,
    ExplorerResponse,
    QueryRequest,
    QueryResponse,
    ScoreBreakdown,
)


class RetrievalService:
    def __init__(
        self,
        repository: RetrievalRepository,
        llm_provider: LlmProvider,
        embedding_provider: EmbeddingProvider,
        *,
        mcp_adapters: Sequence[McpSearchAdapter] = (),
        mcp_source: McpSearchSource | None = None,
        closer: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        if mcp_adapters and mcp_source is not None:
            raise ValueError("Configure either mcp_adapters or mcp_source, not both")
        self.repository = repository
        self.llm_provider = llm_provider
        self.embedding_provider = embedding_provider
        self.mcp_source = mcp_source or (
            AdapterMcpSearchSource(tuple(mcp_adapters)) if mcp_adapters else None
        )
        self._closer = closer

    async def close(self) -> None:
        if self._closer is not None:
            await self._closer()
            self._closer = None

    async def explorer(
        self,
        slug: str,
        *,
        version_id: uuid.UUID | None = None,
        topic: str | None = None,
    ) -> ExplorerResponse:
        pin = await self.repository.pin_group(slug, version_id)
        bundle = await self.repository.explorer(pin)
        visible_claims, visible_evidence = await self._visible_claims(pin, bundle.claims)
        if topic:
            query = topic.casefold()
            visible_claims = tuple(
                claim
                for claim in visible_claims
                if query in f"{claim.subject} {claim.predicate} {claim.object_text}".casefold()
            )
        used_entity_ids = {
            claim.subject_entity_id
            for claim in visible_claims
            if claim.subject_entity_id is not None
        }
        entities = tuple(entity for entity in bundle.entities if entity.id in used_entity_ids)
        return ExplorerResponse(
            version_id=pin.version.id,
            policy_epoch=pin.policy_epoch,
            knowledge_dna=self._knowledge_dna(pin),
            health=self._health(pin),
            entities=[
                ExplorerEntity(id=entity.id, name=entity.name, type=entity.entity_type)
                for entity in sorted(
                    entities,
                    key=lambda item: (item.name.casefold(), item.id.bytes),
                )
            ],
            claims=[
                self._claim_view(claim, visible_evidence)
                for claim in sorted(visible_claims, key=lambda item: item.id.bytes)
            ],
        )

    async def evidence(
        self,
        slug: str,
        evidence_id: uuid.UUID,
        *,
        version_id: uuid.UUID | None = None,
    ) -> EvidenceSnippet:
        pin = await self.repository.pin_group(slug, version_id)
        evidence = await self.repository.evidence(pin, evidence_id)
        if evidence is None:
            raise not_found("Evidence")
        policy = await self.repository.current_policy(pin.group_id)
        if evidence.vault_id in policy.denied_vault_ids:
            raise not_found("Evidence")
        if not await self.repository.version_is_available(pin.version.id):
            raise version_gone()
        return self._evidence_snippet(evidence)

    async def query(self, slug: str, command: QueryRequest) -> QueryResponse:
        pin = await self.repository.pin_group(slug, command.version_id)
        try:
            embeddings = await self.embedding_provider.embed((command.question,))
            if len(embeddings) != 1:
                raise ProviderError("Embedding provider returned an unexpected vector count")
            baseline = await self.repository.baseline_search(
                pin,
                command.question,
                embeddings[0],
                limit=RRF_LIMIT,
            )
        except (BaselineUnavailable, ProviderError) as error:
            raise RetrievalError(
                ErrorCode.RETRIEVAL_UNAVAILABLE,
                "The PostgreSQL retrieval baseline is unavailable.",
                status_code=503,
            ) from error

        mcp_results, degraded = await self._search_mcp(pin, command.question)
        baseline_candidates = {
            candidate.chunk_id: candidate
            for candidate in (*baseline.fts, *baseline.semantic)
            if self._candidate_visible(pin, candidate)
        }
        mcp_chunk_ids = tuple(candidate.chunk_id for result in mcp_results for candidate in result)
        hydrated = await self.repository.hydrate_candidates(pin, mcp_chunk_ids)
        candidates = {
            **baseline_candidates,
            **{
                chunk_id: candidate
                for chunk_id, candidate in hydrated.items()
                if self._candidate_visible(pin, candidate)
            },
        }
        ranked_sources: list[tuple[uuid.UUID, ...]] = [
            tuple(
                candidate.chunk_id for candidate in baseline.fts if candidate.chunk_id in candidates
            ),
            tuple(
                candidate.chunk_id
                for candidate in baseline.semantic
                if candidate.chunk_id in candidates
            ),
        ]
        for result in mcp_results:
            ranked_sources.append(
                tuple(
                    item.chunk_id
                    for item in sorted(result, key=lambda candidate: candidate.rank)
                    if item.chunk_id in candidates
                )
            )
        fused = reciprocal_rank_fusion(ranked_sources)
        rrf_scores = dict(fused)
        retained = [candidates[chunk_id] for chunk_id, _ in fused if chunk_id in candidates]
        conflict_ids = tuple(
            {
                candidate.conflict_set_id
                for candidate in retained
                if candidate.conflict_set_id is not None
            }
        )
        forced = await self.repository.conflict_candidates(pin, conflict_ids)
        for candidate in forced:
            if self._candidate_visible(pin, candidate) and candidate.chunk_id not in {
                item.chunk_id for item in retained
            }:
                retained.append(candidate)
        ranked = rerank_candidates(retained, rrf_scores)

        bundle = await self.repository.explorer(pin)
        claims = {claim.id: claim for claim in bundle.claims}
        evidence_ids = tuple(
            dict.fromkeys(
                evidence_id for item in ranked for evidence_id in item.candidate.evidence_ids
            )
        )
        evidence_records = await self.repository.evidence_many(pin, evidence_ids)
        visible_evidence = {
            item.id: item for item in evidence_records if item.vault_id not in pin.denied_vault_ids
        }
        contexts = self._contexts(ranked, claims, visible_evidence)
        if contexts:
            try:
                generated = await self.llm_provider.generate(command.question, contexts)
            except ProviderError as error:
                raise RetrievalError(
                    ErrorCode.RETRIEVAL_UNAVAILABLE,
                    "The answer provider is unavailable.",
                    status_code=503,
                ) from error
        else:
            generated = ()
        referenced_ids = self._validate_generated(generated, contexts)

        current_policy = await self.repository.current_policy(pin.group_id)
        if (
            current_policy.policy_epoch != pin.policy_epoch
            or current_policy.denied_vault_ids != pin.denied_vault_ids
        ):
            raise RetrievalError(
                ErrorCode.POLICY_EPOCH_CHANGED,
                "Group visibility changed while the query was running; retry the query.",
                status_code=409,
            )
        if not await self.repository.version_is_available(pin.version.id):
            raise version_gone()
        context_by_id = {context.citation_id: context for context in contexts}
        if any(
            context_by_id[citation_id].vault_id in current_policy.denied_vault_ids
            for citation_id in referenced_ids
        ):
            raise RetrievalError(
                ErrorCode.POLICY_EPOCH_CHANGED,
                "A cited source was revoked while the query was running.",
                status_code=409,
            )

        cited_evidence = {
            citation_id: visible_evidence[context_by_id[citation_id].evidence_id]
            for citation_id in referenced_ids
        }
        cited_claims = {
            evidence.claim_id: claims[evidence.claim_id]
            for evidence in cited_evidence.values()
            if evidence.claim_id in claims
        }
        score = self._score_breakdown(ranked)
        relevant_conflicts: set[uuid.UUID] = {
            item.candidate.conflict_set_id
            for item in ranked
            if item.candidate.conflict_set_id is not None
        }
        response = QueryResponse(
            version_id=pin.version.id,
            policy_epoch=pin.policy_epoch,
            answer=[
                AnswerParagraph(text=item.text.strip(), citation_ids=list(item.citation_ids))
                for item in generated
            ],
            citations=[
                self._citation(citation_id, cited_evidence[citation_id])
                for citation_id in sorted(referenced_ids, key=lambda item: item.bytes)
            ],
            conflicts=self._conflict_views(
                bundle,
                claims,
                visible_evidence,
                relevant_conflicts,
            ),
            confidence=(
                sum(claim.confidence for claim in cited_claims.values()) / len(cited_claims)
                if cited_claims
                else 0.0
            ),
            score_breakdown=score,
            freshness=(
                sum(item.freshness for item in cited_evidence.values()) / len(cited_evidence)
                if cited_evidence
                else 0.0
            ),
            degraded_engines=sorted(set((*pin.version.degraded_engines, *degraded))),
        )
        await self.repository.record_successful_query(
            pin,
            SuccessfulQueryRecord(
                question=command.question,
                paragraphs=tuple(generated),
                cited_evidence_ids=tuple(sorted(referenced_ids, key=lambda item: item.bytes)),
                activated_chunk_ids=tuple(
                    sorted(
                        {context_by_id[item].chunk_id for item in referenced_ids},
                        key=lambda item: item.bytes,
                    )
                ),
                score_breakdown={
                    key: float(value)
                    for key, value in response.score_breakdown.model_dump().items()
                },
                confidence=response.confidence,
                degraded_engines=tuple(response.degraded_engines),
            ),
        )
        return response

    async def _search_mcp(
        self, pin: QueryPin, question: str
    ) -> tuple[tuple[tuple[McpCandidate, ...], ...], tuple[str, ...]]:
        if self.mcp_source is None:
            return (), ()
        batch = await self.mcp_source.search(
            pin.version.id,
            question,
            limit=RRF_LIMIT,
        )
        return batch.ranked_lists, batch.degraded_engines

    async def _visible_claims(
        self, pin: QueryPin, claims: Sequence[ClaimRecord]
    ) -> tuple[tuple[ClaimRecord, ...], dict[uuid.UUID, EvidenceRecord]]:
        evidence_ids = tuple(
            dict.fromkeys(evidence_id for claim in claims for evidence_id in claim.evidence_ids)
        )
        evidence = await self.repository.evidence_many(pin, evidence_ids)
        visible = {item.id: item for item in evidence if item.vault_id not in pin.denied_vault_ids}
        return (
            tuple(claim for claim in claims if any(item in visible for item in claim.evidence_ids)),
            visible,
        )

    @staticmethod
    def _candidate_visible(pin: QueryPin, candidate: RetrievalCandidate) -> bool:
        return (
            candidate.version_id == pin.version.id
            and candidate.vault_id not in pin.denied_vault_ids
        )

    @staticmethod
    def _contexts(
        ranked: Sequence[RankedCandidate],
        claims: dict[uuid.UUID, ClaimRecord],
        evidence: dict[uuid.UUID, EvidenceRecord],
    ) -> tuple[LlmContext, ...]:
        contexts: list[LlmContext] = []
        seen: set[uuid.UUID] = set()
        for ranked_item in ranked:
            claim = claims.get(ranked_item.candidate.claim_id)
            if claim is None:
                continue
            for evidence_id in ranked_item.candidate.evidence_ids:
                item = evidence.get(evidence_id)
                if item is None or item.claim_id != claim.id or item.id in seen:
                    continue
                seen.add(item.id)
                contexts.append(
                    LlmContext(
                        citation_id=item.id,
                        evidence_id=item.id,
                        chunk_id=item.chunk_id,
                        claim=f"{claim.subject} {claim.predicate} {claim.object_text}",
                        claim_id=claim.id,
                        vault_id=item.vault_id,
                        snippet=item.quote[:500],
                        path=item.path,
                        heading=item.heading,
                    )
                )
        return tuple(contexts)

    @staticmethod
    def _validate_generated(
        generated: Iterable[GeneratedParagraph], contexts: Sequence[LlmContext]
    ) -> frozenset[uuid.UUID]:
        available = {context.citation_id for context in contexts}
        referenced: set[uuid.UUID] = set()
        for item in generated:
            text = getattr(item, "text", None)
            citation_ids = getattr(item, "citation_ids", None)
            if not isinstance(text, str) or not text.strip() or not citation_ids:
                raise RetrievalError(
                    ErrorCode.VALIDATION_ERROR,
                    "Every factual answer paragraph must contain a valid citation.",
                    status_code=422,
                )
            paragraph_citations = set(citation_ids)
            unknown = paragraph_citations - available
            if unknown:
                raise RetrievalError(
                    ErrorCode.VALIDATION_ERROR,
                    "The answer provider returned a citation outside the pinned evidence set.",
                    status_code=422,
                    details={"unknownCitationIds": sorted(str(item) for item in unknown)},
                )
            referenced.update(paragraph_citations)
        return frozenset(referenced)

    @staticmethod
    def _claim_view(
        claim: ClaimRecord, visible_evidence: dict[uuid.UUID, EvidenceRecord]
    ) -> ExplorerClaim:
        return ExplorerClaim(
            id=claim.id,
            subject=claim.subject,
            predicate=claim.predicate,
            object=claim.object_text,
            confidence=claim.confidence,
            conflict_set_id=claim.conflict_set_id,
            evidence_ids=[item for item in claim.evidence_ids if item in visible_evidence],
        )

    @staticmethod
    def _evidence_snippet(evidence: EvidenceRecord) -> EvidenceSnippet:
        return EvidenceSnippet(
            evidence_id=evidence.id,
            snippet=evidence.quote[:500],
            vault_alias=evidence.vault_alias,
            path=evidence.path,
            heading=evidence.heading,
            line_start=evidence.line_start,
            line_end=evidence.line_end,
            chunk_id=evidence.chunk_id,
            revision_id=evidence.revision_id,
            revision_at=evidence.revision_at,
        )

    @classmethod
    def _citation(cls, citation_id: uuid.UUID, evidence: EvidenceRecord) -> CitationView:
        snippet = cls._evidence_snippet(evidence)
        return CitationView(id=citation_id, **snippet.model_dump())

    @classmethod
    def _conflict_views(
        cls,
        bundle: ExplorerBundle,
        claims: dict[uuid.UUID, ClaimRecord],
        visible_evidence: dict[uuid.UUID, EvidenceRecord],
        relevant: set[uuid.UUID],
    ) -> list[ConflictView]:
        result: list[ConflictView] = []
        for conflict in sorted(bundle.conflicts, key=lambda item: item.id.bytes):
            if conflict.id not in relevant:
                continue
            visible_claims = [
                claims[claim_id]
                for claim_id in conflict.claim_ids
                if claim_id in claims
                and any(item in visible_evidence for item in claims[claim_id].evidence_ids)
            ]
            if len(visible_claims) < 2:
                continue
            result.append(
                ConflictView(
                    conflict_set_id=conflict.id,
                    subject=conflict.subject,
                    predicate=conflict.predicate,
                    claims=[cls._claim_view(item, visible_evidence) for item in visible_claims],
                )
            )
        return result

    @staticmethod
    def _score_breakdown(ranked: Sequence[RankedCandidate]) -> ScoreBreakdown:
        if not ranked:
            return ScoreBreakdown(
                bm25=0,
                semantic=0,
                graph=0,
                memory=0,
                confidence=0,
                interference=0,
                rrf=0,
            )
        top = ranked[0]
        maximum_rrf = max(item.rrf for item in ranked)
        return ScoreBreakdown(
            bm25=top.bm25,
            semantic=top.semantic,
            graph=top.graph,
            memory=top.memory,
            confidence=top.confidence,
            interference=top.interference,
            rrf=top.rrf / maximum_rrf if maximum_rrf else 0,
        )

    @staticmethod
    def _knowledge_dna(pin: QueryPin) -> KnowledgeDna:
        dna = pin.version.knowledge_dna
        return KnowledgeDna(
            topics=[KnowledgeTopic(name=item.name, share=item.share) for item in dna.topics],
            entity_types=dna.entity_types,
            source_diversity=dna.source_diversity,
            freshness=dna.freshness,
            conflict_ratio=dna.conflict_ratio,
        )

    @staticmethod
    def _health(pin: QueryPin) -> BrainHealth:
        health = pin.version.health
        return BrainHealth(
            score=health.score,
            provenance_completeness=health.provenance_completeness,
            extraction_coverage=health.extraction_coverage,
            source_diversity=health.source_diversity,
            freshness=health.freshness,
            consistency=health.consistency,
        )
