import asyncio
import logging
import signal
from pathlib import Path
from typing import Protocol

from app.compiler.openai_providers import openai_compiler_providers
from app.compiler.pipeline import KnowledgeCompiler
from app.compiler.providers import (
    DeterministicFakeEmbeddingProvider,
    DeterministicFakeExtractionProvider,
)
from app.compiler.sqlalchemy_worker import SqlCompileWorker
from app.config import get_settings
from app.db.session import create_engine, create_session_factory
from app.observability import configure_json_logging
from app.vault_sync.object_store import ContentAddressedObjectStore


class WorkerDispatcher(Protocol):
    async def run(self, stopped: asyncio.Event) -> None: ...


def create_dispatcher() -> SqlCompileWorker:
    settings = get_settings()
    if settings.ai_provider == "openai":
        if settings.openai_api_key is None:
            raise RuntimeError("OpenAI compiler requires an API key")
        embedding, extraction = openai_compiler_providers(
            base_url=settings.openai_base_url,
            api_key=settings.openai_api_key.get_secret_value(),
            llm_model=settings.llm_model,
            embedding_model=settings.embedding_model,
            timeout_seconds=settings.provider_timeout_seconds,
            batch_size=settings.compiler_embedding_batch_size,
            max_chars=settings.compiler_embedding_max_chars,
        )
    else:
        embedding = DeterministicFakeEmbeddingProvider(dimensions=1_536)
        extraction = DeterministicFakeExtractionProvider()
    compiler = KnowledgeCompiler(embedding, extraction)
    return SqlCompileWorker(
        create_session_factory(create_engine()),
        ContentAddressedObjectStore(Path(settings.object_store_path)),
        compiler,
        settings,
    )


async def run(dispatcher: WorkerDispatcher | None = None) -> None:
    settings = get_settings()
    configure_json_logging(settings.log_level)
    logger = logging.getLogger("group-brain-worker")
    stopped = asyncio.Event()
    loop = asyncio.get_running_loop()

    for signum in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(signum, stopped.set)

    logger.info("worker_ready", extra={"environment": settings.environment})
    selected = dispatcher or create_dispatcher()
    await selected.run(stopped)
    logger.info("worker_stopped")


if __name__ == "__main__":
    asyncio.run(run())
