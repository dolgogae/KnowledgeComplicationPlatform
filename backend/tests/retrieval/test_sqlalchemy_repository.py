from __future__ import annotations

import uuid
from pathlib import Path
from typing import cast

import pytest
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db.enums import CompileState
from app.retrieval.dependencies import create_default_retrieval_service
from app.retrieval.domain import (
    GeneratedParagraph,
    HealthRecord,
    KnowledgeDnaRecord,
    QueryPin,
    RetrievalVersion,
    SuccessfulQueryRecord,
)
from app.retrieval.errors import BaselineUnavailable
from app.retrieval.sqlalchemy_repository import (
    SqlAlchemyRetrievalRepository,
    citation_pairs,
    usage_pairs,
)


class _Rows:
    def all(self) -> list[object]:
        return []


class _CaptureSession:
    def __init__(self, *, failure: Exception | None = None) -> None:
        self.statements: list[str] = []
        self.failure = failure

    async def __aenter__(self) -> _CaptureSession:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def execute(self, statement: object, parameters: object) -> _Rows:
        del parameters
        self.statements.append(str(statement))
        if self.failure is not None:
            raise self.failure
        return _Rows()


class _Factory:
    def __init__(self, session: _CaptureSession) -> None:
        self.session = session

    def __call__(self) -> _CaptureSession:
        return self.session


def _pin() -> QueryPin:
    group_id = uuid.UUID(int=1)
    return QueryPin(
        group_id,
        "group",
        RetrievalVersion(
            uuid.UUID(int=2),
            group_id,
            CompileState.READY,
            1,
            KnowledgeDnaRecord(),
            HealthRecord(1, 1, 1, 1, 1, 1),
        ),
        1,
        frozenset(),
    )


@pytest.mark.asyncio
async def test_baseline_uses_separate_fts_and_pgvector_rankings() -> None:
    session = _CaptureSession()
    repository = SqlAlchemyRetrievalRepository(
        cast(async_sessionmaker[AsyncSession], _Factory(session))
    )

    result = await repository.baseline_search(_pin(), "java", [0.1] * 1_536, limit=40)

    assert result.fts == () and result.semantic == ()
    assert "websearch_to_tsquery" in session.statements[0]
    assert "g.state = 'ACTIVE'" in session.statements[0]
    assert "<=> CAST(:embedding AS vector)" in session.statements[1]
    assert "g.state = 'ACTIVE'" in session.statements[1]


@pytest.mark.asyncio
async def test_baseline_database_failure_maps_to_defined_unavailability() -> None:
    repository = SqlAlchemyRetrievalRepository(
        cast(
            async_sessionmaker[AsyncSession],
            _Factory(_CaptureSession(failure=SQLAlchemyError("offline"))),
        )
    )

    with pytest.raises(BaselineUnavailable):
        await repository.baseline_search(_pin(), "java", [0.1] * 1_536, limit=40)


def test_query_learning_preserves_reused_citations_and_bounds_coactivation() -> None:
    evidence_id = uuid.UUID(int=10)
    first = uuid.UUID(int=11)
    second = uuid.UUID(int=12)
    record = SuccessfulQueryRecord(
        question="Java?",
        paragraphs=(
            GeneratedParagraph("First", (evidence_id,)),
            GeneratedParagraph("Second", (evidence_id,)),
        ),
        cited_evidence_ids=(evidence_id,),
        activated_chunk_ids=(first, second, first),
        score_breakdown={},
        confidence=0.8,
        degraded_engines=(),
    )

    assert citation_pairs(record) == ((0, evidence_id), (1, evidence_id))
    assert usage_pairs(record.activated_chunk_ids) == ((first, second), (second, first))
    assert usage_pairs((first,)) == ((first, first),)
    assert all(source != target for source, target in usage_pairs((first, second)))


@pytest.mark.asyncio
async def test_production_composition_uses_sql_and_1536d_fake_baseline(
    tmp_path: Path,
) -> None:
    settings = Settings.model_validate(
        {
            "environment": "Production",
            "ai_provider": "fake",
            "provider_workspace_path": str(tmp_path / "providers"),
            "mcp_lock_path": str(tmp_path / "missing-lock.json"),
        }
    )
    service = create_default_retrieval_service(settings)
    try:
        assert isinstance(service.repository, SqlAlchemyRetrievalRepository)
        vectors = await service.embedding_provider.embed(("java",))
        assert len(vectors[0]) == 1_536
    finally:
        await service.close()
