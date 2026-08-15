from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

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


@dataclass(frozen=True, slots=True)
class ProviderInstallation:
    node_executable: Path
    entry_path: Path
    npm_integrity: str
    extra_arguments: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.node_executable.is_absolute() or not self.entry_path.is_absolute():
            raise ValueError("provider installation paths must be absolute")


@dataclass(frozen=True, slots=True)
class NativeSearchDescriptor:
    engine: str
    package: str
    version: str
    commit: str
    search_tool: str
    build_tool: str | None
    fixed_arguments: tuple[str, ...]


ClientFactory = Callable[[ProviderProcessConfig], NativeMcpClient]
Parser = Callable[[Mapping[str, object]], tuple[ProviderSearchHit, ...]]
ArgumentsFactory = Callable[[str, int], Mapping[str, object]]


class NativeSearchMcpAdapter:
    """Maps a native file-level MCP search tool onto trusted chunk IDs."""

    def __init__(
        self,
        descriptor: NativeSearchDescriptor,
        installation: ProviderInstallation,
        lock: McpLock,
        workspaces: IsolatedWorkspaceManager,
        parser: Parser,
        search_arguments: ArgumentsFactory,
        *,
        client_factory: ClientFactory = NativeMcpClient,
        max_results: int = 40,
    ) -> None:
        self._descriptor = descriptor
        self._installation = installation
        self._lock = lock
        self._workspaces = workspaces
        self._parser = parser
        self._search_arguments = search_arguments
        self._client_factory = client_factory
        self._max_results = max_results
        self._lock.validate(self._config(None))

    @property
    def engine(self) -> str:
        return self._descriptor.engine

    def _config(self, workspace: Path | None) -> ProviderProcessConfig:
        argv = (
            str(self._installation.node_executable),
            str(self._installation.entry_path),
            *self._installation.extra_arguments,
        )
        if workspace is not None:
            argv = (*argv, str(workspace), *self._descriptor.fixed_arguments)
        return ProviderProcessConfig(
            engine=self.engine,
            version=self._descriptor.version,
            argv=argv,
            artifact_path=self._installation.entry_path,
            artifact_integrity=self._installation.npm_integrity,
            max_results=self._max_results,
        )

    async def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            self.engine,
            self._descriptor.version,
            ("build", "search", "health", "destroy"),
        )

    async def build(self, group_version: uuid.UUID, isolated_workspace: Path) -> ArtifactReference:
        expected = self._workspaces.workspace_for(group_version, self.engine).resolve(strict=True)
        if isolated_workspace.resolve(strict=True) != expected:
            raise ProviderProtocolError("provider build workspace does not match Group version")
        manifest = ChunkManifest.load(isolated_workspace, group_version)
        client = self._client_factory(self._config(isolated_workspace))
        try:
            tools = await client.list_tools()
            required = {self._descriptor.search_tool}
            if self._descriptor.build_tool is not None:
                required.add(self._descriptor.build_tool)
            if not required <= set(tools):
                raise ProviderProtocolError(
                    f"provider is missing required tools: {sorted(required - set(tools))}"
                )
            if self._descriptor.build_tool is not None:
                await client.call_tool(
                    self._descriptor.build_tool,
                    {},
                    timeout_seconds=self._config(isolated_workspace).benchmark_timeout_seconds,
                )
        finally:
            await client.close()
        checksum = self._workspaces.checksum(isolated_workspace)
        return ArtifactReference(
            group_version,
            self.engine,
            isolated_workspace,
            checksum,
            {
                "package": self._descriptor.package,
                "version": self._descriptor.version,
                "commit": self._descriptor.commit,
                "searchTool": self._descriptor.search_tool,
                "manifestVersion": 1,
                "mappedChunkCount": sum(len(file.chunks) for file in manifest.files),
            },
        )

    async def search(
        self, artifact: ArtifactReference, query: str
    ) -> Sequence[NormalizedSearchResult]:
        if artifact.engine != self.engine:
            raise ProviderProtocolError("artifact engine does not match adapter")
        if not query.strip():
            raise ProviderProtocolError("provider search query cannot be blank")
        workspace = self._workspaces.workspace_for(artifact.group_version_id, self.engine)
        if artifact.location.resolve(strict=True) != workspace.resolve(strict=True):
            raise ProviderProtocolError("provider artifact does not match isolated workspace")
        self._workspaces.validate_artifact(workspace, artifact.location)
        if self._workspaces.checksum(artifact.location) != artifact.checksum:
            raise ProviderProtocolError("immutable provider artifact checksum changed")
        manifest = ChunkManifest.load(workspace, artifact.group_version_id)

        started = time.monotonic()
        client = self._client_factory(self._config(workspace))
        try:
            result = await client.call_tool(
                self._descriptor.search_tool,
                self._search_arguments(query, self._max_results),
            )
        finally:
            await client.close()
        latency_ms = (time.monotonic() - started) * 1000
        hits = self._parser(result)
        normalized: list[NormalizedSearchResult] = []
        seen: set[uuid.UUID] = set()
        for hit in hits:
            safe_path = normalize_manifest_path(hit.path)
            chunks = manifest.chunks_for(safe_path, hit.line)
            for chunk in chunks:
                if chunk.chunk_id in seen:
                    continue
                seen.add(chunk.chunk_id)
                normalized.append(
                    NormalizedSearchResult(
                        chunk_id=chunk.chunk_id,
                        engine=self.engine,
                        rank=len(normalized) + 1,
                        native_score=hit.native_score,
                        score_kind=hit.score_kind,
                        matched_reason=(
                            f"{self._descriptor.search_tool} matched manifest path {safe_path}"
                        )[:500],
                        latency_ms=latency_ms,
                    )
                )
                if len(normalized) >= self._max_results:
                    break
            if len(normalized) >= self._max_results:
                break
        if self._workspaces.checksum(artifact.location) != artifact.checksum:
            raise ProviderProtocolError("provider mutated immutable artifact during search")
        return tuple(normalized)

    async def health(self) -> ProviderHealth:
        try:
            self._lock.validate(self._config(None))
        except Exception as exc:
            return ProviderHealth(self.engine, False, False, str(exc))
        return ProviderHealth(
            self.engine,
            True,
            False,
            "verified installation; runtime health is checked during build/search",
        )

    async def destroy(self, artifact: ArtifactReference) -> None:
        if artifact.engine != self.engine:
            raise ProviderProtocolError("artifact engine does not match adapter")
        workspace = self._workspaces.workspace_for(artifact.group_version_id, self.engine)
        self._workspaces.validate_artifact(workspace, artifact.location)
        self._workspaces.destroy(workspace)

    async def close(self) -> None:
        # A short-lived native process is closed after every build/search operation.
        return None
