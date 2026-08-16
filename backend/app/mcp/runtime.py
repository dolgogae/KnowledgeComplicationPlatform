from __future__ import annotations

import json
import tempfile
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, cast

from app.config import Settings
from app.mcp.adapters.arrowhead import ArrowheadAdapter, ArrowheadDaemonConfig
from app.mcp.adapters.mcpvault import McpVaultAdapter
from app.mcp.adapters.native_search import ProviderInstallation
from app.mcp.adapters.obsidian_mcp import ObsidianMcpAdapter
from app.mcp.adapters.vaultforge import VaultForgeAdapter
from app.mcp.errors import LockValidationError
from app.mcp.kernel import McpProviderKernel
from app.mcp.lockfile import McpLock, repository_lock_path
from app.mcp.records import EngineArtifactRepository
from app.mcp.types import (
    ArtifactReference,
    McpProvider,
    NormalizedSearchResult,
    ProviderCapabilities,
    ProviderHealth,
    ProviderProcessConfig,
)
from app.mcp.workspace import IsolatedWorkspaceManager

ALL_MCP_ENGINES = ("obsidian-mcp", "arrowhead", "mcpvault", "vaultforge")


class UnavailableMcpProvider:
    """Fail-closed placeholder that makes missing lock/binaries observable."""

    def __init__(self, engine: str, detail: str) -> None:
        self.engine = engine
        self.detail = detail

    async def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(self.engine, "unavailable", ())

    async def build(self, group_version: uuid.UUID, isolated_workspace: Path) -> ArtifactReference:
        del group_version, isolated_workspace
        raise LockValidationError(self.detail)

    async def search(
        self, artifact: ArtifactReference, query: str
    ) -> Sequence[NormalizedSearchResult]:
        del artifact, query
        raise LockValidationError(self.detail)

    async def health(self) -> ProviderHealth:
        return ProviderHealth(self.engine, False, False, self.detail)

    async def destroy(self, artifact: ArtifactReference) -> None:
        del artifact
        raise LockValidationError(self.detail)

    async def close(self) -> None:
        return None


def _raw_lock(path: Path) -> dict[str, dict[str, Any]]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        values = cast(list[dict[str, Any]], document["providers"])
        return {str(item["id"]): item for item in values}
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise LockValidationError(f"cannot inspect MCP lock evidence: {exc}") from exc


def _npm_provider(
    engine: str,
    settings: Settings,
    lock: McpLock,
    raw: Mapping[str, dict[str, Any]],
    workspaces: IsolatedWorkspaceManager,
) -> McpProvider:
    entry = raw[engine]
    artifact = cast(dict[str, object], entry["artifact"])
    relative = Path(str(artifact["entry"]))
    integrity = str(artifact["npmIntegrity"])
    installation = ProviderInstallation(
        node_executable=settings.mcp_node_executable,
        entry_path=(settings.mcp_node_runtime_root / relative).resolve(),
        npm_integrity=integrity,
    )
    if engine == "mcpvault":
        return McpVaultAdapter(installation, lock, workspaces)
    return VaultForgeAdapter(installation, lock, workspaces)


def _rust_provider(
    engine: str,
    settings: Settings,
    lock: McpLock,
    raw: Mapping[str, dict[str, Any]],
    workspaces: IsolatedWorkspaceManager,
) -> McpProvider:
    entry = raw[engine]
    if entry.get("verified") is not True:
        raise LockValidationError(f"provider {engine} is unverified in mcp-lock.json")
    binary = (
        settings.mcp_obsidian_binary if engine == "obsidian-mcp" else settings.mcp_arrowhead_binary
    ).resolve()
    config = ProviderProcessConfig(
        engine=engine,
        version=str(entry["version"]),
        argv=(str(binary),),
        artifact_path=binary,
        startup_timeout_seconds=settings.mcp_startup_timeout_seconds,
        query_timeout_seconds=settings.mcp_query_timeout_seconds,
        benchmark_timeout_seconds=settings.mcp_benchmark_timeout_seconds,
    )
    if engine == "obsidian-mcp":
        return ObsidianMcpAdapter(config, lock, workspaces)
    daemon_digest = settings.mcp_arrowhead_daemon_sha256
    if daemon_digest is None:
        raise LockValidationError("Arrowhead daemon checksum is not configured")
    daemon = settings.mcp_arrowhead_daemon_binary.resolve()
    return ArrowheadAdapter(
        config,
        ArrowheadDaemonConfig((str(daemon),), daemon, daemon_digest),
        lock,
        workspaces,
    )


def create_mcp_kernel(
    settings: Settings,
    artifact_repository: EngineArtifactRepository,
) -> McpProviderKernel:
    lock_path = settings.mcp_lock_path or repository_lock_path()
    try:
        workspaces = IsolatedWorkspaceManager(Path(settings.provider_workspace_path) / "artifacts")
    except OSError as exc:
        workspaces = IsolatedWorkspaceManager(Path(tempfile.mkdtemp(prefix="kcp-mcp-disabled-")))
        detail = f"MCP workspace unavailable: {type(exc).__name__}: {exc}"
        return McpProviderKernel(
            tuple(UnavailableMcpProvider(engine, detail) for engine in ALL_MCP_ENGINES),
            workspaces,
            artifact_repository,
        )
    try:
        lock = McpLock.load(lock_path)
        raw = _raw_lock(lock_path)
    except Exception as exc:
        detail = f"MCP lock unavailable: {type(exc).__name__}: {exc}"
        return McpProviderKernel(
            tuple(UnavailableMcpProvider(engine, detail) for engine in ALL_MCP_ENGINES),
            workspaces,
            artifact_repository,
        )
    providers: list[McpProvider] = []
    for engine in ALL_MCP_ENGINES:
        try:
            provider = (
                _npm_provider(engine, settings, lock, raw, workspaces)
                if engine in {"mcpvault", "vaultforge"}
                else _rust_provider(engine, settings, lock, raw, workspaces)
            )
        except Exception as exc:
            provider = UnavailableMcpProvider(engine, f"{type(exc).__name__}: {exc}")
        providers.append(provider)
    return McpProviderKernel(tuple(providers), workspaces, artifact_repository)
