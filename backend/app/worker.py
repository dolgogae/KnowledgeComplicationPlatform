import asyncio
import logging
import signal
from typing import Protocol

from app.config import get_settings
from app.observability import configure_json_logging


class WorkerDispatcher(Protocol):
    async def run(self, stopped: asyncio.Event) -> None: ...


async def run(dispatcher: WorkerDispatcher | None = None) -> None:
    settings = get_settings()
    configure_json_logging(settings.log_level)
    logger = logging.getLogger("group-brain-worker")
    stopped = asyncio.Event()
    loop = asyncio.get_running_loop()

    for signum in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(signum, stopped.set)

    logger.info("worker_ready", extra={"environment": settings.environment})
    if dispatcher is None:
        await stopped.wait()
    else:
        await dispatcher.run(stopped)
    logger.info("worker_stopped")


if __name__ == "__main__":
    asyncio.run(run())
