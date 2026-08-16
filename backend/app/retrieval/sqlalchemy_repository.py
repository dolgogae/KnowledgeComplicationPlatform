from __future__ import annotations

import math
import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.enums import CompileState, EvidenceStance, GrantState, QueryState
from app.db.models import (
    Chunk,
    Citation,
    Claim,
    ConflictClaim,
    ConflictSet,
    ContributionGrant,
    Document,
    Entity,
    Evidence,
    GroupBrain,
    GroupBrainVersion,
    KnowledgeGraphEdge,
    QueryRun,
    UsageEvent,
    VaultRevision,
    VaultSource,
)
from app.retrieval.domain import (
    BaselineSearchResult,
    ClaimRecord,
    ConflictRecord,
    EntityRecord,
    EvidenceRecord,
    ExplorerBundle,
    HealthRecord,
    KnowledgeDnaRecord,
    PolicySnapshot,
    QueryPin,
    RetrievalCandidate,
    RetrievalVersion,
    SuccessfulQueryRecord,
    TopicShare,
)
from app.retrieval.errors import BaselineUnavailable, RetrievalError, not_found, version_gone
from app.schemas.common import ErrorCode


def citation_pairs(record: SuccessfulQueryRecord) -> tuple[tuple[int, uuid.UUID], ...]:
    return tuple(
        (index, evidence_id)
        for index, paragraph in enumerate(record.paragraphs)
        for evidence_id in dict.fromkeys(paragraph.citation_ids)
        if evidence_id in record.cited_evidence_ids
    )


def usage_pairs(chunk_ids: Sequence[uuid.UUID]) -> tuple[tuple[uuid.UUID, uuid.UUID], ...]:
    activated = tuple(dict.fromkeys(chunk_ids))[:12]
    if len(activated) == 1:
        return ((activated[0], activated[0]),)
    return tuple(
        (source_id, target_id)
        for source_id in activated
        for target_id in activated
        if source_id != target_id
    )


class SqlAlchemyRetrievalRepository:
    """Version-pinned PostgreSQL FTS/pgvector and canonical-knowledge store."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self.session_factory = session_factory

    async def pin_group(self, slug: str, version_id: uuid.UUID | None) -> QueryPin:
        async with self.session_factory() as session:
            group = await session.scalar(select(GroupBrain).where(GroupBrain.slug == slug))
            if group is None or not group.is_public:
                raise not_found("Group")
            selected = version_id or group.live_version_id
            if selected is None:
                raise RetrievalError(
                    ErrorCode.RETRIEVAL_UNAVAILABLE,
                    "This Group Brain does not have a live version.",
                    status_code=503,
                )
            version = await session.get(GroupBrainVersion, selected)
            if (
                version is None
                or version.group_brain_id != group.id
                or version.state not in {CompileState.READY, CompileState.READY_DEGRADED}
            ):
                raise version_gone()
            denied = await self._denied_vault_ids(session, group.id)
            if await self._version_contains_denied(session, version.id, denied):
                raise version_gone()
            return QueryPin(
                group_id=group.id,
                group_slug=group.slug,
                version=self._version(version),
                policy_epoch=group.policy_epoch,
                denied_vault_ids=denied,
            )

    async def current_policy(self, group_id: uuid.UUID) -> PolicySnapshot:
        async with self.session_factory() as session:
            group = await session.get(GroupBrain, group_id)
            if group is None:
                raise not_found("Group")
            return PolicySnapshot(
                group.policy_epoch,
                await self._denied_vault_ids(session, group.id),
            )

    async def version_is_available(self, version_id: uuid.UUID) -> bool:
        async with self.session_factory() as session:
            version = await session.get(GroupBrainVersion, version_id)
            if version is None or version.state not in {
                CompileState.READY,
                CompileState.READY_DEGRADED,
            }:
                return False
            denied = await self._denied_vault_ids(session, version.group_brain_id)
            return not await self._version_contains_denied(session, version.id, denied)

    async def explorer(self, pin: QueryPin) -> ExplorerBundle:
        async with self.session_factory() as session:
            entities = (
                await session.scalars(
                    select(Entity).where(Entity.group_version_id == pin.version.id)
                )
            ).all()
            claims = (
                await session.scalars(select(Claim).where(Claim.group_version_id == pin.version.id))
            ).all()
            evidence_rows = (
                await session.execute(
                    select(Evidence.claim_id, Evidence.id)
                    .join(Chunk, Chunk.id == Evidence.chunk_id)
                    .join(Document, Document.id == Chunk.document_id)
                    .join(
                        ContributionGrant,
                        ContributionGrant.id == Document.contribution_grant_id,
                    )
                    .where(
                        Document.group_version_id == pin.version.id,
                        ContributionGrant.state == GrantState.ACTIVE,
                    )
                )
            ).all()
            evidence_by_claim: defaultdict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
            for claim_id, evidence_id in evidence_rows:
                evidence_by_claim[claim_id].append(evidence_id)
            conflict_rows = (
                await session.execute(
                    select(ConflictClaim.claim_id, ConflictClaim.conflict_set_id)
                    .join(ConflictSet, ConflictSet.id == ConflictClaim.conflict_set_id)
                    .where(ConflictSet.group_version_id == pin.version.id)
                )
            ).all()
            conflict_by_claim = {claim_id: conflict_id for claim_id, conflict_id in conflict_rows}
            conflicts = (
                await session.scalars(
                    select(ConflictSet).where(ConflictSet.group_version_id == pin.version.id)
                )
            ).all()
            claims_by_conflict: defaultdict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
            for claim_id, conflict_id in conflict_rows:
                claims_by_conflict[conflict_id].append(claim_id)
            return ExplorerBundle(
                entities=tuple(
                    EntityRecord(item.id, pin.version.id, item.name, item.entity_type)
                    for item in entities
                ),
                claims=tuple(
                    ClaimRecord(
                        item.id,
                        pin.version.id,
                        item.subject_entity_id,
                        item.subject_text,
                        item.predicate,
                        item.object_text,
                        item.confidence,
                        tuple(sorted(evidence_by_claim[item.id], key=lambda value: value.bytes)),
                        conflict_by_claim.get(item.id),
                    )
                    for item in claims
                ),
                conflicts=tuple(
                    ConflictRecord(
                        item.id,
                        pin.version.id,
                        item.subject_text,
                        item.predicate,
                        tuple(sorted(claims_by_conflict[item.id], key=lambda value: value.bytes)),
                    )
                    for item in conflicts
                ),
            )

    async def evidence(self, pin: QueryPin, evidence_id: uuid.UUID) -> EvidenceRecord | None:
        rows = await self.evidence_many(pin, (evidence_id,))
        return rows[0] if rows else None

    async def evidence_many(
        self, pin: QueryPin, evidence_ids: Sequence[uuid.UUID]
    ) -> tuple[EvidenceRecord, ...]:
        if not evidence_ids:
            return ()
        async with self.session_factory() as session:
            rows = (
                await session.execute(
                    select(Evidence, Document, VaultRevision, VaultSource)
                    .join(Chunk, Chunk.id == Evidence.chunk_id)
                    .join(Document, Document.id == Chunk.document_id)
                    .join(VaultRevision, VaultRevision.id == Evidence.vault_revision_id)
                    .join(VaultSource, VaultSource.id == VaultRevision.vault_source_id)
                    .where(
                        Evidence.id.in_(tuple(evidence_ids)),
                        Document.group_version_id == pin.version.id,
                    )
                )
            ).all()
            return tuple(
                self._evidence(item, document, revision, vault)
                for item, document, revision, vault in rows
            )

    async def baseline_search(
        self,
        pin: QueryPin,
        question: str,
        embedding: Sequence[float],
        *,
        limit: int,
    ) -> BaselineSearchResult:
        try:
            return await self._baseline_search(pin, question, embedding, limit=limit)
        except SQLAlchemyError as exc:
            raise BaselineUnavailable("PostgreSQL FTS/pgvector baseline is unavailable") from exc

    async def _baseline_search(
        self,
        pin: QueryPin,
        question: str,
        embedding: Sequence[float],
        *,
        limit: int,
    ) -> BaselineSearchResult:
        vector = "[" + ",".join(format(float(value), ".12g") for value in embedding) + "]"
        async with self.session_factory() as session:
            fts_rows = (
                await session.execute(
                    text(
                        """
                        SELECT c.id,
                               ts_rank_cd(
                                   c.search_tsv,
                                   websearch_to_tsquery('simple', :query)
                               ) score
                          FROM chunks c
                          JOIN documents d ON d.id = c.document_id
                          JOIN contribution_grants g ON g.id = d.contribution_grant_id
                         WHERE d.group_version_id = :version_id
                           AND g.state = 'ACTIVE'
                           AND c.search_tsv @@ websearch_to_tsquery('simple', :query)
                         ORDER BY score DESC, c.id ASC
                         LIMIT :limit
                        """
                    ),
                    {"query": question, "version_id": pin.version.id, "limit": limit},
                )
            ).all()
            semantic_rows = (
                await session.execute(
                    text(
                        """
                        SELECT c.id,
                               1 - (c.embedding <=> CAST(:embedding AS vector)) score
                          FROM chunks c
                          JOIN documents d ON d.id = c.document_id
                          JOIN contribution_grants g ON g.id = d.contribution_grant_id
                         WHERE d.group_version_id = :version_id
                           AND g.state = 'ACTIVE'
                           AND c.embedding IS NOT NULL
                         ORDER BY c.embedding <=> CAST(:embedding AS vector), c.id ASC
                         LIMIT :limit
                        """
                    ),
                    {"embedding": vector, "version_id": pin.version.id, "limit": limit},
                )
            ).all()
            fts_scores = {uuid.UUID(str(row[0])): float(row[1]) for row in fts_rows}
            semantic_scores = {uuid.UUID(str(row[0])): float(row[1]) for row in semantic_rows}
            ordered_ids = tuple(dict.fromkeys((*fts_scores.keys(), *semantic_scores.keys())))
            candidates = await self._candidates(
                session,
                pin,
                ordered_ids,
                bm25=fts_scores,
                semantic=semantic_scores,
            )
            return BaselineSearchResult(
                tuple(candidates[item] for item in fts_scores if item in candidates),
                tuple(candidates[item] for item in semantic_scores if item in candidates),
            )

    async def hydrate_candidates(
        self, pin: QueryPin, chunk_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, RetrievalCandidate]:
        if not chunk_ids:
            return {}
        async with self.session_factory() as session:
            return await self._candidates(session, pin, tuple(chunk_ids))

    async def conflict_candidates(
        self, pin: QueryPin, conflict_set_ids: Sequence[uuid.UUID]
    ) -> tuple[RetrievalCandidate, ...]:
        if not conflict_set_ids:
            return ()
        async with self.session_factory() as session:
            chunk_ids = tuple(
                (
                    await session.scalars(
                        select(Evidence.chunk_id)
                        .join(ConflictClaim, ConflictClaim.claim_id == Evidence.claim_id)
                        .join(Chunk, Chunk.id == Evidence.chunk_id)
                        .join(Document, Document.id == Chunk.document_id)
                        .join(
                            ContributionGrant,
                            ContributionGrant.id == Document.contribution_grant_id,
                        )
                        .where(
                            ConflictClaim.conflict_set_id.in_(tuple(conflict_set_ids)),
                            Evidence.stance == EvidenceStance.SUPPORTS,
                            Document.group_version_id == pin.version.id,
                            ContributionGrant.state == GrantState.ACTIVE,
                        )
                        .distinct()
                    )
                ).all()
            )
            candidates = await self._candidates(session, pin, chunk_ids)
            return tuple(candidates[item] for item in chunk_ids if item in candidates)

    async def record_successful_query(self, pin: QueryPin, record: SuccessfulQueryRecord) -> None:
        async with self.session_factory() as session, session.begin():
            group = await session.scalar(
                select(GroupBrain).where(GroupBrain.id == pin.group_id).with_for_update()
            )
            if group is None:
                raise not_found("Group")
            denied = await self._denied_vault_ids(session, group.id)
            if group.policy_epoch != pin.policy_epoch or denied != pin.denied_vault_ids:
                raise RetrievalError(
                    ErrorCode.POLICY_EPOCH_CHANGED,
                    "Group visibility changed while recording the query.",
                    status_code=409,
                )
            if await self._version_contains_denied(session, pin.version.id, denied):
                raise version_gone()
            query_id = uuid.uuid4()
            now = datetime.now(UTC)
            session.add(
                QueryRun(
                    id=query_id,
                    group_brain_id=pin.group_id,
                    group_version_id=pin.version.id,
                    policy_epoch=pin.policy_epoch,
                    user_id=None,
                    question=record.question,
                    state=QueryState.COMPLETE,
                    answer=[
                        {
                            "text": paragraph.text,
                            "citationIds": [str(item) for item in paragraph.citation_ids],
                        }
                        for paragraph in record.paragraphs
                    ],
                    score_breakdown=record.score_breakdown,
                    confidence=record.confidence,
                    degraded_engines=list(record.degraded_engines),
                    completed_at=now,
                    created_at=now,
                )
            )
            await session.flush()
            session.add_all(
                [
                    Citation(
                        id=uuid.uuid4(),
                        query_run_id=query_id,
                        evidence_id=evidence_id,
                        paragraph_index=index,
                    )
                    for index, evidence_id in citation_pairs(record)
                ]
            )
            session.add_all(
                [
                    UsageEvent(
                        id=uuid.uuid4(),
                        group_brain_id=pin.group_id,
                        group_version_id=pin.version.id,
                        query_run_id=query_id,
                        source_chunk_id=source_id,
                        target_chunk_id=target_id,
                        weight=1.0,
                        occurred_at=now,
                    )
                    for source_id, target_id in usage_pairs(record.activated_chunk_ids)
                ]
            )

    async def _candidates(
        self,
        session: AsyncSession,
        pin: QueryPin,
        chunk_ids: Sequence[uuid.UUID],
        *,
        bm25: dict[uuid.UUID, float] | None = None,
        semantic: dict[uuid.UUID, float] | None = None,
    ) -> dict[uuid.UUID, RetrievalCandidate]:
        if not chunk_ids:
            return {}
        bm25 = bm25 or {}
        semantic = semantic or {}
        rows = (
            await session.execute(
                select(
                    Evidence,
                    Claim,
                    Document,
                    VaultRevision.vault_source_id,
                    ConflictClaim.conflict_set_id,
                )
                .join(Claim, Claim.id == Evidence.claim_id)
                .join(Chunk, Chunk.id == Evidence.chunk_id)
                .join(Document, Document.id == Chunk.document_id)
                .join(VaultRevision, VaultRevision.id == Document.vault_revision_id)
                .join(
                    ContributionGrant,
                    ContributionGrant.id == Document.contribution_grant_id,
                )
                .outerjoin(ConflictClaim, ConflictClaim.claim_id == Claim.id)
                .where(
                    Evidence.chunk_id.in_(tuple(chunk_ids)),
                    Evidence.stance == EvidenceStance.SUPPORTS,
                    Document.group_version_id == pin.version.id,
                    ContributionGrant.state == GrantState.ACTIVE,
                )
            )
        ).all()
        grouped: defaultdict[
            tuple[uuid.UUID, uuid.UUID],
            list[tuple[Evidence, Claim, Document, uuid.UUID, uuid.UUID | None]],
        ] = defaultdict(list)
        for evidence, claim, document, vault_id, conflict_id in rows:
            grouped[(evidence.chunk_id, claim.id)].append(
                (evidence, claim, document, vault_id, conflict_id)
            )
        chosen: dict[
            uuid.UUID,
            tuple[Claim, Document, uuid.UUID, uuid.UUID | None, tuple[uuid.UUID, ...]],
        ] = {}
        for (chunk_id, _), values in grouped.items():
            first = values[0]
            candidate = (
                first[1],
                first[2],
                first[3],
                first[4],
                tuple(sorted({item[0].id for item in values}, key=lambda value: value.bytes)),
            )
            previous = chosen.get(chunk_id)
            if previous is None or (-candidate[0].confidence, candidate[0].id.bytes) < (
                -previous[0].confidence,
                previous[0].id.bytes,
            ):
                chosen[chunk_id] = candidate
        graph, memory = await self._activation_signals(session, pin, tuple(chosen), semantic)
        interference = await self._interference(session, chosen)
        return {
            chunk_id: RetrievalCandidate(
                chunk_id=chunk_id,
                version_id=pin.version.id,
                vault_id=vault_id,
                claim_id=claim.id,
                evidence_ids=evidence_ids,
                bm25=bm25.get(chunk_id, 0.0),
                semantic=semantic.get(chunk_id, 0.0),
                graph=graph.get(chunk_id, 0.0),
                memory=memory.get(chunk_id, 0.0),
                confidence=claim.confidence,
                interference=interference.get(claim.id, 0.0),
                conflict_set_id=conflict_id,
            )
            for chunk_id, (
                claim,
                document,
                vault_id,
                conflict_id,
                evidence_ids,
            ) in chosen.items()
        }

    async def _activation_signals(
        self,
        session: AsyncSession,
        pin: QueryPin,
        chunk_ids: tuple[uuid.UUID, ...],
        semantic: dict[uuid.UUID, float],
    ) -> tuple[dict[uuid.UUID, float], dict[uuid.UUID, float]]:
        now = datetime.now(UTC)
        events = (
            await session.scalars(
                select(UsageEvent).where(
                    UsageEvent.group_brain_id == pin.group_id,
                    UsageEvent.group_version_id == pin.version.id,
                    UsageEvent.occurred_at <= now,
                )
            )
        ).all()
        ages: defaultdict[uuid.UUID, list[float]] = defaultdict(list)
        memory_seen: set[tuple[uuid.UUID, uuid.UUID]] = set()
        coactivation: defaultdict[tuple[uuid.UUID, uuid.UUID], float] = defaultdict(float)
        for event in events:
            age = max(0.0, (now - event.occurred_at).total_seconds() / 86_400)
            event_scope = event.query_run_id or event.id
            for chunk_id in {event.source_chunk_id, event.target_chunk_id}:
                key = (event_scope, chunk_id)
                if key not in memory_seen:
                    memory_seen.add(key)
                    ages[chunk_id].append(age)
            if event.source_chunk_id != event.target_chunk_id:
                coactivation[(event.source_chunk_id, event.target_chunk_id)] += event.weight * (
                    2 ** (-age / 30)
                )
        memory = {
            chunk_id: (
                math.log(sum((age + 1) ** -0.5 for age in ages[chunk_id]))
                if ages[chunk_id]
                else 0.0
            )
            for chunk_id in chunk_ids
        }
        edges = (
            await session.scalars(
                select(KnowledgeGraphEdge).where(
                    KnowledgeGraphEdge.group_version_id == pin.version.id
                )
            )
        ).all()
        co_values = tuple(coactivation.values())
        low = min(co_values, default=0.0)
        high = max(co_values, default=0.0)
        adjacency: defaultdict[uuid.UUID, dict[uuid.UUID, float]] = defaultdict(dict)
        for edge in edges:
            adjacency[edge.source_id][edge.target_id] = (
                adjacency[edge.source_id].get(edge.target_id, 0.0) + edge.weight
            )
        for pair, value in coactivation.items():
            normalized = (value - low) / (high - low) if high > low else (1.0 if value > 0 else 0.0)
            adjacency[pair[0]][pair[1]] = adjacency[pair[0]].get(pair[1], 0.0) + min(
                0.10, 0.10 * normalized
            )
        seed_values = {item: max(0.0, semantic.get(item, 0.0)) for item in chunk_ids}
        seed_total = sum(seed_values.values())
        seed = (
            {item: value / seed_total for item, value in seed_values.items()} if seed_total else {}
        )
        activation = dict(seed)
        for _ in range(3):
            spread: defaultdict[uuid.UUID, float] = defaultdict(float)
            for source, targets in adjacency.items():
                total = sum(max(0.0, value) for value in targets.values())
                if total <= 0:
                    continue
                for target, weight in targets.items():
                    spread[target] += activation.get(source, 0.0) * max(0.0, weight) / total
            activation = {
                node: max(0.0, 0.65 * seed.get(node, 0.0) + 0.35 * spread.get(node, 0.0))
                for node in set(seed) | set(spread)
            }
        return ({item: activation.get(item, 0.0) for item in chunk_ids}, memory)

    async def _interference(
        self,
        session: AsyncSession,
        chosen: dict[
            uuid.UUID,
            tuple[Claim, Document, uuid.UUID, uuid.UUID | None, tuple[uuid.UUID, ...]],
        ],
    ) -> dict[uuid.UUID, float]:
        conflict_ids = {item[3] for item in chosen.values() if item[3] is not None}
        if not conflict_ids:
            return {}
        rows = (
            await session.execute(
                select(ConflictClaim.conflict_set_id, Claim.id, Claim.confidence)
                .join(Claim, Claim.id == ConflictClaim.claim_id)
                .where(ConflictClaim.conflict_set_id.in_(conflict_ids))
            )
        ).all()
        by_conflict: defaultdict[uuid.UUID, list[tuple[uuid.UUID, float]]] = defaultdict(list)
        for conflict_id, claim_id, confidence in rows:
            by_conflict[conflict_id].append((claim_id, confidence))
        result: dict[uuid.UUID, float] = {}
        for claim, _, _, conflict_id, _ in chosen.values():
            if conflict_id is None:
                continue
            opposing = sum(
                confidence
                for claim_id, confidence in by_conflict[conflict_id]
                if claim_id != claim.id
            )
            total = claim.confidence + opposing
            result[claim.id] = opposing / total if total else 0.0
        return result

    @staticmethod
    async def _denied_vault_ids(session: AsyncSession, group_id: uuid.UUID) -> frozenset[uuid.UUID]:
        values = (
            await session.scalars(
                select(ContributionGrant.vault_source_id).where(
                    ContributionGrant.group_brain_id == group_id,
                    ContributionGrant.state.in_((GrantState.PAUSED, GrantState.REVOKED)),
                )
            )
        ).all()
        return frozenset(values)

    @staticmethod
    async def _version_contains_denied(
        session: AsyncSession,
        version_id: uuid.UUID,
        denied: frozenset[uuid.UUID],
    ) -> bool:
        if not denied:
            return False
        value = await session.scalar(
            select(func.count(Document.id))
            .join(VaultRevision, VaultRevision.id == Document.vault_revision_id)
            .where(
                Document.group_version_id == version_id,
                VaultRevision.vault_source_id.in_(denied),
            )
        )
        return bool(value)

    @staticmethod
    def _version(value: GroupBrainVersion) -> RetrievalVersion:
        dna = value.knowledge_dna or {}
        health = value.health or {}
        raw_topics = cast(list[dict[str, Any]], dna.get("top_topics", []))
        raw_types = cast(list[list[object]], dna.get("entity_type_distribution", []))
        diversity = cast(dict[str, object], dna.get("source_diversity", {}))
        freshness = cast(dict[str, object], dna.get("freshness", {}))
        return RetrievalVersion(
            id=value.id,
            group_id=value.group_brain_id,
            state=value.state,
            policy_epoch=value.policy_epoch,
            knowledge_dna=KnowledgeDnaRecord(
                topics=tuple(
                    TopicShare(str(item.get("label", "")), float(item.get("share", 0)))
                    for item in raw_topics
                ),
                entity_types={
                    str(item[0]): float(cast(float | int | str, item[1])) for item in raw_types
                },
                source_diversity=float(
                    cast(float | int | str, diversity.get("normalized_entropy", 0))
                ),
                freshness=float(cast(float | int | str, freshness.get("mean", 0))),
                conflict_ratio=float(dna.get("conflict_ratio", 0)),
            ),
            health=HealthRecord(
                score=float(health.get("score", value.health_score or 0)),
                provenance_completeness=float(health.get("provenance_completeness", 0)),
                extraction_coverage=float(health.get("extraction_coverage", 0)),
                source_diversity=float(health.get("source_diversity", 0)),
                freshness=float(health.get("freshness", 0)),
                consistency=float(health.get("consistency", 0)),
            ),
            degraded_engines=tuple(value.degraded_engines),
            available=True,
        )

    @staticmethod
    def _evidence(
        value: Evidence,
        document: Document,
        revision: VaultRevision,
        vault: VaultSource,
    ) -> EvidenceRecord:
        return EvidenceRecord(
            id=value.id,
            version_id=document.group_version_id,
            claim_id=value.claim_id,
            chunk_id=value.chunk_id,
            vault_id=vault.id,
            vault_alias=vault.alias,
            path=value.path,
            heading=value.heading,
            line_start=value.line_start,
            line_end=value.line_end,
            quote=value.quote,
            revision_id=revision.id,
            revision_at=revision.created_at,
            freshness=value.freshness,
        )
