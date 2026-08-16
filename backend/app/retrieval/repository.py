from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Sequence
from typing import Protocol

from app.db.enums import CompileState
from app.retrieval.domain import (
    BaselineSearchResult,
    ClaimRecord,
    ConflictRecord,
    EntityRecord,
    EvidenceRecord,
    ExplorerBundle,
    PolicySnapshot,
    QueryPin,
    RetrievalCandidate,
    RetrievalGroup,
    RetrievalVersion,
    SuccessfulQueryRecord,
)
from app.retrieval.errors import BaselineUnavailable, RetrievalError, not_found, version_gone
from app.schemas.common import ErrorCode


class RetrievalRepository(Protocol):
    async def pin_group(self, slug: str, version_id: uuid.UUID | None) -> QueryPin: ...

    async def current_policy(self, group_id: uuid.UUID) -> PolicySnapshot: ...

    async def version_is_available(self, version_id: uuid.UUID) -> bool: ...

    async def explorer(self, pin: QueryPin) -> ExplorerBundle: ...

    async def evidence(self, pin: QueryPin, evidence_id: uuid.UUID) -> EvidenceRecord | None: ...

    async def evidence_many(
        self, pin: QueryPin, evidence_ids: Sequence[uuid.UUID]
    ) -> tuple[EvidenceRecord, ...]: ...

    async def baseline_search(
        self,
        pin: QueryPin,
        question: str,
        embedding: Sequence[float],
        *,
        limit: int,
    ) -> BaselineSearchResult:
        """Return separate PostgreSQL FTS and pgvector rankings.

        Implementations must keep BM25/ts_rank and vector similarity as distinct
        candidate signals. Their native values are normalized only after RRF.
        """
        ...

    async def hydrate_candidates(
        self, pin: QueryPin, chunk_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, RetrievalCandidate]: ...

    async def conflict_candidates(
        self, pin: QueryPin, conflict_set_ids: Sequence[uuid.UUID]
    ) -> tuple[RetrievalCandidate, ...]: ...

    async def record_successful_query(
        self, pin: QueryPin, record: SuccessfulQueryRecord
    ) -> None: ...


class InMemoryRetrievalRepository:
    def __init__(self) -> None:
        self.groups: dict[str, RetrievalGroup] = {}
        self.versions: dict[uuid.UUID, RetrievalVersion] = {}
        self.entities: dict[uuid.UUID, EntityRecord] = {}
        self.claims: dict[uuid.UUID, ClaimRecord] = {}
        self.conflicts: dict[uuid.UUID, ConflictRecord] = {}
        self.evidence_records: dict[uuid.UUID, EvidenceRecord] = {}
        self.candidates: dict[tuple[uuid.UUID, uuid.UUID], RetrievalCandidate] = {}
        self.fts_order: dict[tuple[uuid.UUID, str], tuple[uuid.UUID, ...]] = {}
        self.semantic_order: dict[tuple[uuid.UUID, str], tuple[uuid.UUID, ...]] = {}
        self.baseline_failure = False
        self.searched_versions: list[uuid.UUID] = []
        self.on_baseline_search: Callable[[QueryPin], Awaitable[None]] | None = None
        self.successful_queries: list[SuccessfulQueryRecord] = []

    async def pin_group(self, slug: str, version_id: uuid.UUID | None) -> QueryPin:
        group = self.groups.get(slug)
        if group is None or not group.is_public:
            raise not_found("Group")
        selected_id = version_id or group.live_version_id
        if selected_id is None:
            raise RetrievalError(
                ErrorCode.RETRIEVAL_UNAVAILABLE,
                "This Group Brain does not have a live version.",
                status_code=503,
            )
        version = self.versions.get(selected_id)
        if (
            version is None
            or version.group_id != group.id
            or not version.available
            or version.state not in {CompileState.READY, CompileState.READY_DEGRADED}
        ):
            raise version_gone()
        return QueryPin(
            group_id=group.id,
            group_slug=group.slug,
            version=version,
            policy_epoch=group.policy_epoch,
            denied_vault_ids=frozenset(group.denied_vault_ids),
        )

    async def current_policy(self, group_id: uuid.UUID) -> PolicySnapshot:
        group = next((item for item in self.groups.values() if item.id == group_id), None)
        if group is None:
            raise not_found("Group")
        return PolicySnapshot(group.policy_epoch, frozenset(group.denied_vault_ids))

    async def version_is_available(self, version_id: uuid.UUID) -> bool:
        version = self.versions.get(version_id)
        return bool(version and version.available)

    async def explorer(self, pin: QueryPin) -> ExplorerBundle:
        version_id = pin.version.id
        return ExplorerBundle(
            entities=tuple(
                item for item in self.entities.values() if item.version_id == version_id
            ),
            claims=tuple(item for item in self.claims.values() if item.version_id == version_id),
            conflicts=tuple(
                item for item in self.conflicts.values() if item.version_id == version_id
            ),
        )

    async def evidence(self, pin: QueryPin, evidence_id: uuid.UUID) -> EvidenceRecord | None:
        record = self.evidence_records.get(evidence_id)
        if record is None or record.version_id != pin.version.id:
            return None
        return record

    async def evidence_many(
        self, pin: QueryPin, evidence_ids: Sequence[uuid.UUID]
    ) -> tuple[EvidenceRecord, ...]:
        return tuple(
            record
            for evidence_id in evidence_ids
            if (record := self.evidence_records.get(evidence_id)) is not None
            and record.version_id == pin.version.id
        )

    async def baseline_search(
        self,
        pin: QueryPin,
        question: str,
        embedding: Sequence[float],
        *,
        limit: int,
    ) -> BaselineSearchResult:
        del embedding
        self.searched_versions.append(pin.version.id)
        if self.on_baseline_search is not None:
            await self.on_baseline_search(pin)
        if self.baseline_failure:
            raise BaselineUnavailable("PostgreSQL FTS/pgvector baseline is unavailable")
        available = [
            candidate
            for (version_id, _), candidate in self.candidates.items()
            if version_id == pin.version.id
        ]
        by_id = {candidate.chunk_id: candidate for candidate in available}
        fts_ids = self.fts_order.get((pin.version.id, question))
        semantic_ids = self.semantic_order.get((pin.version.id, question))
        fts = (
            [by_id[item] for item in fts_ids if item in by_id]
            if fts_ids is not None
            else sorted(available, key=lambda item: (-item.bm25, item.chunk_id.bytes))
        )
        semantic = (
            [by_id[item] for item in semantic_ids if item in by_id]
            if semantic_ids is not None
            else sorted(available, key=lambda item: (-item.semantic, item.chunk_id.bytes))
        )
        return BaselineSearchResult(tuple(fts[:limit]), tuple(semantic[:limit]))

    async def hydrate_candidates(
        self, pin: QueryPin, chunk_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, RetrievalCandidate]:
        return {
            chunk_id: candidate
            for chunk_id in chunk_ids
            if (candidate := self.candidates.get((pin.version.id, chunk_id))) is not None
        }

    async def conflict_candidates(
        self, pin: QueryPin, conflict_set_ids: Sequence[uuid.UUID]
    ) -> tuple[RetrievalCandidate, ...]:
        wanted_claims = {
            claim_id
            for conflict_id in conflict_set_ids
            if (conflict := self.conflicts.get(conflict_id)) is not None
            and conflict.version_id == pin.version.id
            for claim_id in conflict.claim_ids
        }
        return tuple(
            candidate
            for (version_id, _), candidate in self.candidates.items()
            if version_id == pin.version.id and candidate.claim_id in wanted_claims
        )

    async def record_successful_query(self, pin: QueryPin, record: SuccessfulQueryRecord) -> None:
        del pin
        self.successful_queries.append(record)

    def replace_group(self, group: RetrievalGroup) -> None:
        self.groups[group.slug] = group

    def set_rankings(
        self,
        version_id: uuid.UUID,
        question: str,
        *,
        fts: Sequence[uuid.UUID],
        semantic: Sequence[uuid.UUID],
    ) -> None:
        self.fts_order[(version_id, question)] = tuple(fts)
        self.semantic_order[(version_id, question)] = tuple(semantic)
