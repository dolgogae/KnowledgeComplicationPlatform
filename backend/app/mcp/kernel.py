from __future__ import annotations

import asyncio
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path

from app.mcp.records import EngineArtifactRepository
from app.mcp.types import (
    ArtifactReference,
    BuildSummary,
    McpProvider,
    ProviderBuildOutcome,
    ProviderHealth,
    ProviderSearchOutcome,
    SearchSummary,
)
from app.mcp.workspace import IsolatedWorkspaceManager


class McpProviderKernel:
    """Orchestrates isolated engines without making MCP a baseline dependency."""

    def __init__(
        self,
        providers: Sequence[McpProvider],
        workspaces: IsolatedWorkspaceManager,
        artifact_repository: EngineArtifactRepository,
    ) -> None:
        engines = [provider.engine for provider in providers]
        if len(set(engines)) != len(engines):
            raise ValueError("MCP provider engines must be unique")
        self._providers = tuple(providers)
        self._workspaces = workspaces
        self._artifact_repository = artifact_repository

    async def build_all(self, group_version_id: uuid.UUID, frozen_vault: Path) -> BuildSummary:
        outcomes: list[ProviderBuildOutcome] = []
        degraded: list[str] = []
        for provider in self._providers:
            await self._artifact_repository.begin(group_version_id, provider.engine)
            try:
                workspace = self._workspaces.prepare(
                    group_version_id, provider.engine, frozen_vault
                )
                artifact = await provider.build(group_version_id, workspace)
                await self._artifact_repository.ready(artifact)
            except asyncio.CancelledError:
                self._workspaces.discard(group_version_id, provider.engine)
                raise
            except Exception as exc:
                self._workspaces.discard(group_version_id, provider.engine)
                detail = f"{type(exc).__name__}: {exc}"
                await self._artifact_repository.failed(group_version_id, provider.engine, detail)
                outcomes.append(ProviderBuildOutcome(provider.engine, None, detail))
                degraded.append(provider.engine)
            else:
                outcomes.append(ProviderBuildOutcome(provider.engine, artifact))
        return BuildSummary(tuple(outcomes), tuple(degraded), baseline_available=True)

    async def search_all(
        self, artifacts: Mapping[str, ArtifactReference], query: str
    ) -> SearchSummary:
        outcomes: list[ProviderSearchOutcome] = []
        degraded: list[str] = []
        for provider in self._providers:
            artifact = artifacts.get(provider.engine)
            if artifact is None:
                detail = "artifact unavailable"
                outcomes.append(ProviderSearchOutcome(provider.engine, (), detail))
                degraded.append(provider.engine)
                continue
            try:
                results = tuple(await provider.search(artifact, query))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                detail = f"{type(exc).__name__}: {exc}"
                outcomes.append(ProviderSearchOutcome(provider.engine, (), detail))
                degraded.append(provider.engine)
            else:
                outcomes.append(ProviderSearchOutcome(provider.engine, results))
        return SearchSummary(tuple(outcomes), tuple(degraded), baseline_available=True)

    async def health(self) -> tuple[ProviderHealth, ...]:
        return tuple([await provider.health() for provider in self._providers])

    async def destroy(self, artifact: ArtifactReference) -> None:
        provider = next((item for item in self._providers if item.engine == artifact.engine), None)
        if provider is None:
            raise ValueError(f"unknown MCP provider {artifact.engine}")
        try:
            await provider.destroy(artifact)
        except Exception:
            if not artifact.location.exists():
                await self._artifact_repository.destroyed(
                    artifact.group_version_id, artifact.engine
                )
            raise
        else:
            await self._artifact_repository.destroyed(artifact.group_version_id, artifact.engine)

    async def close(self) -> None:
        for provider in self._providers:
            await provider.close()
