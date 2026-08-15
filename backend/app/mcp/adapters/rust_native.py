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

from app.mcp.adapters.descriptors import ProviderDescriptor
from app.mcp.adapters.manifest import ChunkManifest, normalize_manifest_path
from app.mcp.adapters.native import NativeMcpClient
from app.mcp.adapters.parsers import ProviderSearchHit
from app.mcp.errors import ProviderProtocolError
from app.mcp.lockfile import McpLock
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
class RustProviderSession:
    client: NativeMcpClient
    manifest: ChunkManifest
    auxiliary: AuxiliaryProcess | None


class RustLexicalMcpAdapter(ABC):
    """Lifecycle for pinned Rust providers layered on the shared native client."""

    def __init__(
        self,
        descriptor: ProviderDescriptor,
        config: ProviderProcessConfig,
        lock: McpLock,
        workspaces: IsolatedWorkspaceManager,
    ) -> None:
        if (config.engine, config.version) != (descriptor.engine, descriptor.version):
            raise ValueError("process config does not match provider descriptor")
        lock.validate(config)
        self.descriptor = descriptor
        self._config = config
        self._workspaces = workspaces
        self._sessions: dict[uuid.UUID, RustProviderSession] = {}
        self._session_lock = asyncio.Lock()

    @property
    def engine(self) -> str:
        return self.descriptor.engine

    @abstractmethod
    def process_config(self, workspace: Path) -> ProviderProcessConfig: ...

    @abstractmethod
    def parse_search(self, value: Mapping[str, object]) -> tuple[ProviderSearchHit, ...]: ...

    @abstractmethod
    def search_arguments(self, query: str) -> Mapping[str, object]: ...

    async def start_auxiliary(
        self, workspace: Path, manifest: ChunkManifest
    ) -> AuxiliaryProcess | None:
        return None

    async def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            self.engine, self.descriptor.version, ("build", "search", "health", "destroy")
        )

    async def _open(self, version_id: uuid.UUID, workspace: Path) -> RustProviderSession:
        manifest = ChunkManifest.load(workspace, version_id)
        auxiliary = await self.start_auxiliary(workspace, manifest)
        client = NativeMcpClient(self.process_config(workspace))
        try:
            tools = await client.list_tools()
            if self.descriptor.search_tool not in tools:
                raise ProviderProtocolError(
                    f"provider is missing lexical tool {self.descriptor.search_tool}"
                )
        except BaseException:
            await client.close()
            if auxiliary is not None:
                await auxiliary.close()
            raise
        session = RustProviderSession(client, manifest, auxiliary)
        self._sessions[version_id] = session
        return session

    async def _session(self, artifact: ArtifactReference) -> RustProviderSession:
        async with self._session_lock:
            session = self._sessions.get(artifact.group_version_id)
            if session is not None:
                return session
            workspace = self._workspaces.workspace_for(artifact.group_version_id, self.engine)
            return await self._open(artifact.group_version_id, workspace)

    async def build(self, group_version: uuid.UUID, workspace: Path) -> ArtifactReference:
        expected = self._workspaces.workspace_for(group_version, self.engine).resolve(strict=True)
        if workspace.resolve(strict=True) != expected:
            raise ProviderProtocolError("provider workspace does not match Group version")
        async with self._session_lock:
            if group_version in self._sessions:
                raise ProviderProtocolError("provider version session already exists")
            session = await self._open(group_version, workspace)
            artifact_dir = workspace.parent / "adapter-artifact"
            artifact_dir.mkdir(mode=0o700)
            (artifact_dir / "descriptor.json").write_text(
                json.dumps(
                    {
                        "engine": self.engine,
                        "version": self.descriptor.version,
                        "commit": self.descriptor.commit,
                        "searchTool": self.descriptor.search_tool,
                        "semanticMode": "disabled",
                        "mappedChunkCount": sum(
                            len(file.chunks) for file in session.manifest.files
                        ),
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                encoding="utf-8",
            )
        location = self._workspaces.validate_artifact(workspace, artifact_dir)
        return ArtifactReference(
            group_version,
            self.engine,
            location,
            self._workspaces.checksum(location),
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
        if artifact.engine != self.engine or not query.strip():
            raise ProviderProtocolError("artifact engine mismatch or blank query")
        workspace = self._workspaces.workspace_for(artifact.group_version_id, self.engine)
        self._workspaces.validate_artifact(workspace, artifact.location)
        if self._workspaces.checksum(artifact.location) != artifact.checksum:
            raise ProviderProtocolError("immutable provider artifact checksum changed")
        session = await self._session(artifact)
        started = time.monotonic()
        try:
            native = await session.client.call_tool(
                self.descriptor.search_tool, self.search_arguments(query)
            )
            hits = self.parse_search(native)
        except BaseException:
            await self._drop(artifact.group_version_id)
            raise
        latency_ms = (time.monotonic() - started) * 1000
        normalized: list[NormalizedSearchResult] = []
        seen: set[uuid.UUID] = set()
        for hit in hits:
            safe_path = normalize_manifest_path(hit.path)
            for chunk in session.manifest.chunks_for(safe_path, hit.line):
                if chunk.chunk_id in seen:
                    continue
                seen.add(chunk.chunk_id)
                normalized.append(
                    NormalizedSearchResult(
                        chunk.chunk_id,
                        self.engine,
                        len(normalized) + 1,
                        hit.native_score,
                        hit.score_kind,
                        f"{self.descriptor.search_tool} matched manifest path {safe_path}",
                        latency_ms,
                    )
                )
                if len(normalized) >= self._config.max_results:
                    return tuple(normalized)
        return tuple(normalized)

    async def health(self) -> ProviderHealth:
        try:
            for session in self._sessions.values():
                await session.client.list_tools()
        except Exception as exc:
            return ProviderHealth(self.engine, False, False, str(exc))
        return ProviderHealth(self.engine, True)

    async def _drop(self, version_id: uuid.UUID) -> None:
        session = self._sessions.pop(version_id, None)
        if session is None:
            return
        await session.client.close()
        if session.auxiliary is not None:
            await session.auxiliary.close()

    async def destroy(self, artifact: ArtifactReference) -> None:
        workspace = self._workspaces.workspace_for(artifact.group_version_id, self.engine)
        self._workspaces.validate_artifact(workspace, artifact.location)
        await self._drop(artifact.group_version_id)
        self._workspaces.destroy(workspace)

    async def close(self) -> None:
        for version_id in tuple(self._sessions):
            await self._drop(version_id)
