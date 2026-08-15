from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
from collections.abc import Mapping
from typing import Any

from app.mcp.errors import (
    ProviderCrashedError,
    ProviderProtocolError,
    ProviderTimeoutError,
)
from app.mcp.types import ProviderProcessConfig

_ENV_ALLOWLIST = frozenset(
    {
        "LANG",
        "LC_ALL",
        "OBSIDIAN_EMBEDDINGS",
        "OBSIDIAN_EXCLUDE_PATHS",
        "OBSIDIAN_LOG_LEVEL",
        "OBSIDIAN_MCP_DATA",
        "OBSIDIAN_TANTIVY",
        "OBSIDIAN_TOOLS",
        "OBSIDIAN_WATCH",
        "PATH",
        "TMPDIR",
        "TZ",
    }
)


class StdioJsonRpcSupervisor:
    """Owns one hostile-provider process and its newline-framed JSON-RPC stream."""

    def __init__(self, config: ProviderProcessConfig) -> None:
        self._config = config
        self._process: asyncio.subprocess.Process | None = None
        self._stderr_task: asyncio.Task[None] | None = None
        self._stderr = bytearray()
        self._stderr_truncated = False
        self._request_id = 0
        self._request_lock = asyncio.Lock()

    @property
    def running(self) -> bool:
        return self._process is not None and self._process.returncode is None

    @property
    def stderr(self) -> str:
        suffix = "\n[stderr truncated]" if self._stderr_truncated else ""
        return self._stderr.decode("utf-8", errors="replace") + suffix

    def _environment(self) -> Mapping[str, str]:
        unexpected = set(self._config.environment) - _ENV_ALLOWLIST
        if unexpected:
            raise ProviderProtocolError(
                f"provider environment contains forbidden keys: {sorted(unexpected)}"
            )
        environment = {key: value for key, value in os.environ.items() if key in _ENV_ALLOWLIST}
        environment.update(self._config.environment)
        return environment

    async def start(self) -> None:
        if self.running:
            return
        await self.close()
        try:
            self._process = await asyncio.wait_for(
                asyncio.create_subprocess_exec(
                    *self._config.argv,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    env=self._environment(),
                    start_new_session=True,
                    limit=self._config.max_stdout_bytes + 1,
                ),
                timeout=self._config.startup_timeout_seconds,
            )
        except TimeoutError as exc:
            raise ProviderTimeoutError(f"provider {self._config.engine} startup timed out") from exc
        self._stderr.clear()
        self._stderr_truncated = False
        assert self._process.stderr is not None
        self._stderr_task = asyncio.create_task(self._capture_stderr(self._process.stderr))

    async def _capture_stderr(self, stream: asyncio.StreamReader) -> None:
        while chunk := await stream.read(8192):
            remaining = self._config.max_stderr_bytes - len(self._stderr)
            if remaining > 0:
                self._stderr.extend(chunk[:remaining])
            if len(chunk) > remaining:
                self._stderr_truncated = True

    async def request(
        self, method: str, params: Mapping[str, object], *, timeout_seconds: float
    ) -> object:
        async with self._request_lock:
            await self.start()
            process = self._process
            assert process is not None and process.stdin is not None and process.stdout is not None
            self._request_id += 1
            request_id = self._request_id
            payload = self._encode(
                {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
            )
            deadline = asyncio.get_running_loop().time() + timeout_seconds
            try:
                await self._write(process, payload)
                while True:
                    remaining = deadline - asyncio.get_running_loop().time()
                    if remaining <= 0:
                        raise TimeoutError
                    line = await asyncio.wait_for(process.stdout.readline(), remaining)
                    response = await self._decode_response(line, method)
                    if "method" in response and "id" not in response:
                        # Native MCP servers may emit logging/progress notifications while a
                        # request is in flight. Notifications never satisfy a request.
                        continue
                    break
            except TimeoutError as exc:
                await self.close()
                raise ProviderTimeoutError(
                    f"provider {self._config.engine} {method} timed out"
                ) from exc
            except (BrokenPipeError, ConnectionResetError) as exc:
                await self.close()
                raise ProviderCrashedError(
                    f"provider {self._config.engine} closed stdio during {method}"
                ) from exc
            except asyncio.CancelledError:
                await self.close()
                raise
            except ValueError as exc:
                await self.close()
                raise ProviderProtocolError("provider response exceeded stdout limit") from exc

            if (
                not isinstance(response, dict)
                or response.get("jsonrpc") != "2.0"
                or response.get("id") != request_id
            ):
                await self.close()
                raise ProviderProtocolError("provider emitted a mismatched JSON-RPC response")
            if "error" in response:
                error = response["error"]
                await self.close()
                raise ProviderProtocolError(f"provider returned JSON-RPC error: {error!r}")
            if "result" not in response:
                await self.close()
                raise ProviderProtocolError("provider JSON-RPC response has no result")
            return response["result"]

    async def notify(self, method: str, params: Mapping[str, object]) -> None:
        """Send a native JSON-RPC notification without waiting for a response."""

        async with self._request_lock:
            await self.start()
            process = self._process
            assert process is not None and process.stdin is not None
            payload = self._encode({"jsonrpc": "2.0", "method": method, "params": params})
            try:
                await self._write(process, payload)
            except (BrokenPipeError, ConnectionResetError) as exc:
                await self.close()
                raise ProviderCrashedError(
                    f"provider {self._config.engine} closed stdio during {method}"
                ) from exc

    def _encode(self, message: Mapping[str, object]) -> bytes:
        payload = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(payload) > self._config.max_stdout_bytes:
            raise ProviderProtocolError("provider request exceeds protocol size limit")
        return payload

    @staticmethod
    async def _write(process: asyncio.subprocess.Process, payload: bytes) -> None:
        assert process.stdin is not None
        process.stdin.write(payload + b"\n")
        await process.stdin.drain()

    async def _decode_response(self, line: bytes, method: str) -> Mapping[str, Any]:
        process = self._process
        assert process is not None
        if not line:
            return_code = await process.wait()
            detail = self.stderr.strip()
            await self.close()
            raise ProviderCrashedError(
                f"provider {self._config.engine} exited {return_code} during {method}: {detail}"
            )
        if len(line) > self._config.max_stdout_bytes or not line.endswith(b"\n"):
            await self.close()
            raise ProviderProtocolError("provider emitted an oversized or unframed response")
        try:
            response: Any = json.loads(line)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            await self.close()
            raise ProviderProtocolError("provider emitted invalid JSON-RPC") from exc
        if not isinstance(response, dict):
            await self.close()
            raise ProviderProtocolError("provider emitted a non-object JSON-RPC response")
        return response

    async def close(self) -> None:
        process = self._process
        self._process = None
        if process is not None and process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGTERM)
            try:
                await asyncio.wait_for(process.wait(), timeout=2.0)
            except TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                await process.wait()
        if process is not None and process.stdin is not None:
            process.stdin.close()
            with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                await process.stdin.wait_closed()
        task = self._stderr_task
        self._stderr_task = None
        if task is not None:
            if not task.done():
                task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
