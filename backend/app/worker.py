import asyncio
import logging
import signal

from app.config import get_settings


async def run() -> None:
    settings = get_settings()
    logging.basicConfig(level=settings.log_level)
    logger = logging.getLogger("group-brain-worker")
    stopped = asyncio.Event()
    loop = asyncio.get_running_loop()

    for signum in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(signum, stopped.set)

    logger.info("worker_ready", extra={"environment": settings.environment})
    await stopped.wait()
    logger.info("worker_stopped")


if __name__ == "__main__":
    asyncio.run(run())
