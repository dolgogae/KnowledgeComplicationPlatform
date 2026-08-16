from __future__ import annotations

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import Settings
from app.mcp.records import InMemoryEngineArtifactRepository
from app.mcp.runtime import create_mcp_kernel
from app.mcp.sqlalchemy_records import TransactionalArtifactResolver
from app.retrieval.mcp import KernelMcpSearchSource
from app.retrieval.providers import (
    DeterministicFakeEmbeddingProvider,
    DeterministicFakeLlmProvider,
    OpenAICompatibleProvider,
    OpenAIEmbeddingProvider,
)
from app.retrieval.repository import InMemoryRetrievalRepository, RetrievalRepository
from app.retrieval.service import RetrievalService
from app.retrieval.sqlalchemy_repository import SqlAlchemyRetrievalRepository


def create_default_retrieval_service(
    settings: Settings,
    repository: RetrievalRepository | None = None,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> RetrievalService:
    factory = session_factory
    owned_engine = None
    if repository is None and settings.environment.casefold() == "production":
        if factory is None:
            owned_engine = create_async_engine(settings.database_url, pool_pre_ping=True)
            factory = async_sessionmaker(owned_engine, expire_on_commit=False)
        selected_repository: RetrievalRepository = SqlAlchemyRetrievalRepository(factory)
    else:
        selected_repository = repository or InMemoryRetrievalRepository()
    mcp_source = None
    if factory is not None:
        kernel = create_mcp_kernel(settings, InMemoryEngineArtifactRepository())
        mcp_source = KernelMcpSearchSource(
            kernel,
            TransactionalArtifactResolver(factory).for_version,
        )
    else:
        kernel = None

    async def close_runtime() -> None:
        if kernel is not None:
            await kernel.close()
        if owned_engine is not None:
            await owned_engine.dispose()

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
            mcp_source=mcp_source,
            closer=close_runtime if factory is not None else None,
        )
    return RetrievalService(
        selected_repository,
        DeterministicFakeLlmProvider(),
        DeterministicFakeEmbeddingProvider(dimensions=1_536 if factory is not None else 16),
        mcp_source=mcp_source,
        closer=close_runtime if factory is not None else None,
    )


def get_retrieval_service(request: Request) -> RetrievalService:
    return request.app.state.retrieval_service  # type: ignore[no-any-return]
