from __future__ import annotations

from fastapi import Request

from app.config import Settings
from app.retrieval.providers import (
    DeterministicFakeEmbeddingProvider,
    DeterministicFakeLlmProvider,
    OpenAICompatibleProvider,
    OpenAIEmbeddingProvider,
)
from app.retrieval.repository import InMemoryRetrievalRepository, RetrievalRepository
from app.retrieval.service import RetrievalService


def create_default_retrieval_service(
    settings: Settings,
    repository: RetrievalRepository | None = None,
) -> RetrievalService:
    selected_repository = repository or InMemoryRetrievalRepository()
    if settings.ai_provider == "openai":
        provider = OpenAICompatibleProvider(
            base_url=settings.openai_base_url,
            api_key=(
                settings.openai_api_key.get_secret_value()
                if settings.openai_api_key is not None
                else None
            ),
            llm_model=settings.llm_model,
            embedding_model=settings.embedding_model,
            timeout_seconds=settings.provider_timeout_seconds,
        )
        return RetrievalService(
            selected_repository,
            provider,
            OpenAIEmbeddingProvider(provider),
        )
    return RetrievalService(
        selected_repository,
        DeterministicFakeLlmProvider(),
        DeterministicFakeEmbeddingProvider(),
    )


def get_retrieval_service(request: Request) -> RetrievalService:
    return request.app.state.retrieval_service  # type: ignore[no-any-return]
