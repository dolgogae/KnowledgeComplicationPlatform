from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import signal
import time
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from app.mcp.adapters.descriptors import ARROWHEAD
from app.mcp.adapters.manifest import ChunkManifest
from app.mcp.adapters.parsers import ProviderSearchHit, parse_arrowhead_search
from app.mcp.adapters.rust_native import AuxiliaryProcess, RustLexicalMcpAdapter
from app.mcp.errors import LockValidationError, ProviderCrashedError, ProviderTimeoutError
from app.mcp.lockfile import McpLock
from app.mcp.types import ProviderProcessConfig
from app.mcp.workspace import IsolatedWorkspaceManager


@dataclass(frozen=True, slots=True)
class ArrowheadDaemonConfig:
    argv: tuple[str, ...]
    artifact_path: Path
    sha256: str
    max_stderr_bytes: int = 65_536

    def validate(self) -> None:
        if not self.argv or not Path(self.argv[0]).is_absolute():
            raise LockValidationError("Arrowhead daemon requires explicit absolute argv")
        try:
            resolved = self.artifact_path.resolve(strict=True)
        except OSError as exc:
            raise LockValidationError(f"cannot inspect Arrowhead daemon: {exc}") from exc
        if (
            not self.artifact_path.is_absolute()
            or self.artifact_path != resolved
            or self.artifact_path.is_symlink()
            or not self.artifact_path.is_file()
        ):
            raise LockValidationError("Arrowhead daemon must be a regular non-symlink file")
        argv_paths: set[Path] = set()
        for argument in self.argv:
            candidate = Path(argument)
            if candidate.is_absolute():
                with contextlib.suppress(OSError):
                    argv_paths.add(candidate.resolve(strict=True))
        if resolved not in argv_paths:
            raise LockValidationError("pinned Arrowhead daemon must appear in explicit argv")
        digest = hashlib.sha256(resolved.read_bytes()).hexdigest()
        if digest != self.sha256:
            raise LockValidationError("Arrowhead daemon checksum mismatch")
        if self.max_stderr_bytes < 1:
            raise LockValidationError("Arrowhead daemon stderr limit must be positive")


class ManagedArrowheadDaemon(AuxiliaryProcess):
    def __init__(
        self,
        config: ArrowheadDaemonConfig,
        process: asyncio.subprocess.Process,
        stderr_task: asyncio.Task[None],
        stderr: bytearray,
    ) -> None:
        self.config = config
        self.process = process
        self._stderr_task = stderr_task
        self._stderr = stderr

    @classmethod
    async def start(
        cls,
        config: ArrowheadDaemonConfig,
        workspace: Path,
        manifest: ChunkManifest,
        timeout_seconds: float,
    ) -> ManagedArrowheadDaemon:
        stderr = bytearray()
        process = await asyncio.create_subprocess_exec(
            *config.argv,
            "--vault",
            str(workspace),
            "--embedding-model",
            "none",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
            env={
                key: value
                for key, value in os.environ.items()
                if key in {"LANG", "LC_ALL", "PATH", "TMPDIR", "TZ"}
            },
        )
        assert process.stderr is not None
        stderr_stream = process.stderr

        async def capture() -> None:
            while chunk := await stderr_stream.read(8192):
                remaining = config.max_stderr_bytes - len(stderr)
                if remaining > 0:
                    stderr.extend(chunk[:remaining])

        stderr_task = asyncio.create_task(capture())
        daemon = cls(config, process, stderr_task, stderr)
        try:
            await daemon._wait_until_indexed(workspace, len(manifest.files), timeout_seconds)
        except BaseException:
            await daemon.close()
            raise
        return daemon

    async def _wait_until_indexed(
        self, workspace: Path, expected_notes: int, timeout_seconds: float
    ) -> None:
        status_path = workspace / ".arrowhead" / "daemon" / "status.json"
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            if self.process.returncode is not None:
                detail = self._stderr.decode("utf-8", errors="replace")
                raise ProviderCrashedError(
                    f"Arrowhead daemon exited {self.process.returncode}: {detail}"
                )
            try:
                status = json.loads(status_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                await asyncio.sleep(0.05)
                continue
            activity = status.get("activity")
            state = activity.get("state") if isinstance(activity, dict) else None
            if (
                status.get("error_notes") == 0
                and isinstance(status.get("indexed_notes"), int)
                and status["indexed_notes"] >= expected_notes
                and state == "idle"
            ):
                return
            await asyncio.sleep(0.05)
        raise ProviderTimeoutError("Arrowhead daemon initial indexing timed out")

    async def close(self) -> None:
        if self.process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(self.process.pid, signal.SIGTERM)
            try:
                await asyncio.wait_for(self.process.wait(), timeout=2.0)
            except TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(self.process.pid, signal.SIGKILL)
                await self.process.wait()
        if not self._stderr_task.done():
            self._stderr_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._stderr_task


class ArrowheadAdapter(RustLexicalMcpAdapter):
    """Arrowhead v0.11.6 FTS5 adapter with an owned lexical-only daemon."""

    def __init__(
        self,
        config: ProviderProcessConfig,
        daemon_config: ArrowheadDaemonConfig,
        lock: McpLock,
        workspaces: IsolatedWorkspaceManager,
    ) -> None:
        daemon_config.validate()
        self._daemon_config = daemon_config
        super().__init__(ARROWHEAD, config, lock, workspaces)

    def process_config(self, workspace: Path) -> ProviderProcessConfig:
        runtime_dir = workspace.parent / "runtime"
        runtime_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
        config_path = runtime_dir / "arrowhead.toml"
        config_path.write_text(
            f'vault = {json.dumps(str(workspace))}\nembedding_model = ""\n',
            encoding="utf-8",
        )
        return replace(
            self._config,
            argv=(
                *self._config.argv,
                "--vault",
                str(workspace),
                "--config",
                str(config_path),
                "--mcp",
            ),
        )

    async def start_auxiliary(self, workspace: Path, manifest: ChunkManifest) -> AuxiliaryProcess:
        return await ManagedArrowheadDaemon.start(
            self._daemon_config,
            workspace,
            manifest,
            self._config.benchmark_timeout_seconds,
        )

    def parse_search(self, value: Mapping[str, object]) -> tuple[ProviderSearchHit, ...]:
        return parse_arrowhead_search(value)

    def search_arguments(self, query: str) -> dict[str, object]:
        return {"query": query, "limit": self._config.max_results}


ARROWHEAD_DESCRIPTOR = ARROWHEAD
