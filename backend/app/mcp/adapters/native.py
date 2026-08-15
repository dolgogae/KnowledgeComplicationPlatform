from __future__ import annotations

import asyncio
import json
import time
import uuid
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from app.mcp.adapter import CircuitBreaker
from app.mcp.adapters.descriptors import ProviderDescriptor
from app.mcp.adapters.manifest import FrozenVaultChunkManifest
from app.mcp.adapters.parsers import NativeSearchHit
from app.mcp.errors import CircuitOpenError, ProviderProtocolError
from app.mcp.lockfile import McpLock
from app.mcp.supervisor import StdioJsonRpcSupervisor
from app.mcp.types import (
    ArtifactReference,
    NormalizedSearchResult,
    ProviderCapabilities,
    ProviderHealth,
    ProviderProcessConfig,
)
from app.mcp.workspace import IsolatedWorkspaceManager


class AuxiliaryProcess(Protocol):
    async def close(self) -> None: ...


@dataclass(slots=True)
class NativeSession:
    supervisor: StdioJsonRpcSupervisor
    manifest: FrozenVaultChunkManifest
    auxiliary: AuxiliaryProcess | None = None


class NativeLexicalMcpAdapter(ABC):
    """Common standards-compliant MCP client for pinned lexical engines."""

    def __init__(
        self,
        descriptor: ProviderDescriptor,
        config: ProviderProcessConfig,
        lock: McpLock,
        workspaces: IsolatedWorkspaceManager,
    ) -> None:
        if config.engine != descriptor.engine or config.version != descriptor.version:
            raise ValueError("provider process config does not match adapter descriptor")
        lock.validate(config)
        self.descriptor = descriptor
        self._config = config
        self._workspaces = workspaces
        self._sessions: dict[uuid.UUID, NativeSession] = {}
        self._sessions_lock = asyncio.Lock()
        self._breaker = CircuitBreaker()

    @property
    def engine(self) -> str:
        return self.descriptor.engine

    @abstractmethod
    def process_config(self, workspace: Path) -> ProviderProcessConfig:
        """Return explicit argv/env for a single isolated version."""

    @abstractmethod
    def parse_search(self, value: object) -> tuple[NativeSearchHit, ...]: ...

    @abstractmethod
    def search_arguments(self, query: str) -> Mapping[str, object]: ...

    async def start_auxiliary(
        self, workspace: Path, manifest: FrozenVaultChunkManifest
    ) -> AuxiliaryProcess | None:
        return None

    async def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            self.engine,
            self.descriptor.version,
            ("build", "lexical-search", "health", "destroy"),
        )

    async def _open_session(self, group_version_id: uuid.UUID, workspace: Path) -> NativeSession:
        if self._breaker.is_open:
            raise CircuitOpenError(f"provider {self.engine} circuit is open")
        manifest = FrozenVaultChunkManifest.load(workspace)
        auxiliary: AuxiliaryProcess | None = None
        supervisor: StdioJsonRpcSupervisor | None = None
        try:
            auxiliary = await self.start_auxiliary(workspace, manifest)
            supervisor = StdioJsonRpcSupervisor(self.process_config(workspace))
            initialized = await supervisor.request(
                "initialize",
                {
                    "protocolVersion": self.descriptor.protocol_version,
                    "capabilities": {},
                    "clientInfo": {"name": "group-brain", "version": "0.1.0"},
                },
                timeout_seconds=self._config.startup_timeout_seconds,
            )
            if not isinstance(initialized, dict):
                raise ProviderProtocolError("provider initialize result must be an object")
            await supervisor.notify("notifications/initialized", {})
            tools_result = await supervisor.request(
                "tools/list", {}, timeout_seconds=self._config.startup_timeout_seconds
            )
            if not isinstance(tools_result, dict) or not isinstance(
                tools_result.get("tools"), list
            ):
                raise ProviderProtocolError("provider tools/list result is malformed")
            tool_names = {
                tool.get("name")
                for tool in tools_result["tools"]
                if isinstance(tool, dict) and isinstance(tool.get("name"), str)
            }
            if self.descriptor.search_tool not in tool_names:
                raise ProviderProtocolError(
                    f"provider does not expose required lexical tool {self.descriptor.search_tool}"
                )
        except BaseException:
            if supervisor is not None:
                await supervisor.close()
            if auxiliary is not None:
                await auxiliary.close()
            self._breaker.failure()
            raise
        self._breaker.success()
        session = NativeSession(supervisor, manifest, auxiliary)
        self._sessions[group_version_id] = session
        return session

    async def _session(self, artifact: ArtifactReference) -> NativeSession:
        async with self._sessions_lock:
            current = self._sessions.get(artifact.group_version_id)
            if current is not None:
                return current
            workspace = self._workspaces.workspace_for(artifact.group_version_id, self.engine)
            return await self._open_session(artifact.group_version_id, workspace)

    async def build(self, group_version: uuid.UUID, isolated_workspace: Path) -> ArtifactReference:
        async with self._sessions_lock:
            if group_version in self._sessions:
                raise ProviderProtocolError("provider version session already exists")
            session = await self._open_session(group_version, isolated_workspace)
            artifact_dir = isolated_workspace.parent / "adapter-artifact"
            artifact_dir.mkdir(mode=0o700)
            descriptor_path = artifact_dir / "descriptor.json"
            descriptor_path.write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "engine": self.engine,
                        "version": self.descriptor.version,
                        "commit": self.descriptor.commit,
                        "searchTool": self.descriptor.search_tool,
                        "semanticMode": "disabled",
                        "noteCount": session.manifest.note_count,
                        "chunkCount": session.manifest.chunk_count,
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                encoding="utf-8",
            )
            location = self._workspaces.validate_artifact(isolated_workspace, artifact_dir)
            checksum = self._workspaces.checksum(location)
            return ArtifactReference(
                group_version,
                self.engine,
                location,
                checksum,
                {
                    "commit": self.descriptor.commit,
                    "tagObject": self.descriptor.tag_object,
                    "searchTool": self.descriptor.search_tool,
                    "semanticMode": "disabled",
                },
            )

    async def search(
        self, artifact: ArtifactReference, query: str
    ) -> Sequence[NormalizedSearchResult]:
        if artifact.engine != self.engine:
            raise ProviderProtocolError("artifact engine does not match adapter")
        workspace = self._workspaces.workspace_for(artifact.group_version_id, self.engine)
        self._workspaces.validate_artifact(workspace, artifact.location)
        if self._workspaces.checksum(artifact.location) != artifact.checksum:
            raise ProviderProtocolError("immutable provider artifact checksum changed")
        session = await self._session(artifact)
        started = time.monotonic()
        try:
            value = await session.supervisor.request(
                "tools/call",
                {
                    "name": self.descriptor.search_tool,
                    "arguments": dict(self.search_arguments(query)),
                },
                timeout_seconds=self._config.query_timeout_seconds,
            )
            hits = self.parse_search(value)
        except BaseException:
            await self._drop_session(artifact.group_version_id)
            self._breaker.failure()
            raise
        self._breaker.success()
        latency_ms = (time.monotonic() - started) * 1000

        results: list[NormalizedSearchResult] = []
        seen: set[uuid.UUID] = set()
        for hit in hits:
            for chunk in session.manifest.resolve(hit.path, hit.lines):
                if chunk.chunk_id in seen:
                    continue
                seen.add(chunk.chunk_id)
                line_reason = f":{min(hit.lines)}" if hit.lines else ""
                results.append(
                    NormalizedSearchResult(
                        chunk_id=chunk.chunk_id,
                        engine=self.engine,
                        rank=len(results) + 1,
                        native_score=hit.native_score,
                        score_kind=self.descriptor.score_kind,
                        matched_reason=f"lexical match {chunk.path}{line_reason}",
                        latency_ms=latency_ms,
                    )
                )
                if len(results) >= self._config.max_results:
                    return tuple(results)
        if self._workspaces.checksum(artifact.location) != artifact.checksum:
            raise ProviderProtocolError("provider mutated immutable artifact during search")
        return tuple(results)

    async def health(self) -> ProviderHealth:
        if self._breaker.is_open:
            return ProviderHealth(self.engine, False, True, "circuit open")
        try:
            for session in tuple(self._sessions.values()):
                await session.supervisor.request(
                    "ping", {}, timeout_seconds=self._config.startup_timeout_seconds
                )
        except Exception as exc:
            self._breaker.failure()
            return ProviderHealth(self.engine, False, self._breaker.is_open, str(exc))
        self._breaker.success()
        return ProviderHealth(self.engine, True)

    async def _drop_session(self, group_version_id: uuid.UUID) -> None:
        session = self._sessions.pop(group_version_id, None)
        if session is None:
            return
        await session.supervisor.close()
        if session.auxiliary is not None:
            await session.auxiliary.close()

    async def destroy(self, artifact: ArtifactReference) -> None:
        if artifact.engine != self.engine:
            raise ProviderProtocolError("artifact engine does not match adapter")
        workspace = self._workspaces.workspace_for(artifact.group_version_id, self.engine)
        self._workspaces.validate_artifact(workspace, artifact.location)
        await self._drop_session(artifact.group_version_id)
        self._workspaces.destroy(workspace)

    async def close(self) -> None:
        for group_version_id in tuple(self._sessions):
            await self._drop_session(group_version_id)
