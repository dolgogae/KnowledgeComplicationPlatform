from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.retrieval.dependencies import get_retrieval_service
from app.retrieval.service import RetrievalService
from app.schemas.knowledge import EvidenceSnippet, ExplorerResponse, QueryRequest, QueryResponse

router = APIRouter(prefix="/v1/groups", tags=["Knowledge"])

Service = Annotated[RetrievalService, Depends(get_retrieval_service)]


@router.get("/{slug}/explorer", response_model=ExplorerResponse)
async def explore_group(
    slug: str,
    service: Service,
    version_id: Annotated[uuid.UUID | None, Query(alias="versionId")] = None,
    topic: str | None = None,
) -> ExplorerResponse:
    return await service.explorer(slug, version_id=version_id, topic=topic)


@router.get("/{slug}/evidence/{evidence_id}", response_model=EvidenceSnippet)
async def get_evidence_snippet(
    slug: str,
    evidence_id: uuid.UUID,
    service: Service,
    version_id: Annotated[uuid.UUID | None, Query(alias="versionId")] = None,
) -> EvidenceSnippet:
    return await service.evidence(slug, evidence_id, version_id=version_id)


@router.post("/{slug}/query", response_model=QueryResponse)
async def query_group(
    slug: str,
    command: QueryRequest,
    service: Service,
) -> QueryResponse:
    return await service.query(slug, command)
