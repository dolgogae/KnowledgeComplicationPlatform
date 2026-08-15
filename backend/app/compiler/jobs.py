from __future__ import annotations

import asyncio
import logging
from contextlib import suppress

from app.compiler.orchestration import CompileCoordinator


class CompileJobDispatcher:
    def __init__(
        self,
        coordinator: CompileCoordinator,
        *,
        worker_id: str,
        poll_interval_seconds: float = 1.0,
    ) -> None:
        if poll_interval_seconds <= 0:
            raise ValueError("poll interval must be positive")
        self.coordinator = coordinator
        self.worker_id = worker_id
        self.poll_interval_seconds = poll_interval_seconds
        self.logger = logging.getLogger("group-brain-worker.compiler")

    def run_once(self) -> bool:
        job = self.coordinator.run_next(self.worker_id)
        if job is None:
            return False
        self.logger.info(
            "compile_job_completed",
            extra={"job_id": str(job.id), "state": job.state},
        )
        return True

    async def run(self, stopped: asyncio.Event) -> None:
        while not stopped.is_set():
            handled = await asyncio.to_thread(self.run_once)
            if handled:
                continue
            with suppress(TimeoutError):
                await asyncio.wait_for(stopped.wait(), timeout=self.poll_interval_seconds)
