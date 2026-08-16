from __future__ import annotations

import asyncio
import uuid
from collections.abc import Sequence
from pathlib import Path

import pytest

from app.config import Settings
from app.db.enums import EngineArtifactState
from app.mcp.kernel import McpProviderKernel
from app.mcp.records import InMemoryEngineArtifactRepository
from app.mcp.runtime import ALL_MCP_ENGINES, create_mcp_kernel
from app.mcp.types import (
    ArtifactReference,
    NormalizedSearchResult,
    ProviderCapabilities,
    ProviderHealth,
)
from app.mcp.workspace import IsolatedWorkspaceManager


class _ConcurrentProvider:
    def __init__(
        self,
        engine: str,
        started: list[str],
        both_started: asyncio.Event,
        *,
        failure: bool = False,
    ) -> None:
        self.engine = engine
        self.started = started
        self.both_started = both_started
        self.failure = failure

    async def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(self.engine, "1", ("search",))

    async def build(self, group_version: uuid.UUID, isolated_workspace: Path) -> ArtifactReference:
        raise NotImplementedError

    async def search(
        self, artifact: ArtifactReference, query: str
    ) -> Sequence[NormalizedSearchResult]:
        del query
        self.started.append(self.engine)
        if len(self.started) == 2:
            self.both_started.set()
        await asyncio.wait_for(self.both_started.wait(), timeout=0.5)
        if self.failure:
            raise RuntimeError("expected failure")
        return (NormalizedSearchResult(uuid.UUID(int=9), self.engine, 1, 1.0, "rank", "test", 1.0),)

    async def health(self) -> ProviderHealth:
        return ProviderHealth(self.engine, True)

    async def destroy(self, artifact: ArtifactReference) -> None:
        del artifact

    async def close(self) -> None:
        return None


@pytest.mark.asyncio
@pytest.mark.parametrize("contents", [None, "{not-json"])
async def test_missing_or_corrupt_lock_degrades_all_engines(
    tmp_path: Path, contents: str | None
) -> None:
    lock_path = tmp_path / "mcp-lock.json"
    if contents is not None:
        lock_path.write_text(contents, encoding="utf-8")
    settings = Settings.model_validate(
        {
            "provider_workspace_path": str(tmp_path / "providers"),
            "mcp_lock_path": str(lock_path),
        }
    )
    repository = InMemoryEngineArtifactRepository()
    kernel = create_mcp_kernel(settings, repository)
    frozen = tmp_path / "frozen"
    frozen.mkdir()
    (frozen / "note.md").write_text("# Runtime\n", encoding="utf-8")
    version_id = uuid.uuid4()
    try:
        health = await kernel.health()
        built = await kernel.build_all(version_id, frozen)
    finally:
        await kernel.close()

    assert tuple(item.engine for item in health) == ALL_MCP_ENGINES
    assert not any(item.healthy for item in health)
    assert all("lock" in (item.detail or "").casefold() for item in health)
    assert built.baseline_available
    assert built.degraded_engines == ALL_MCP_ENGINES
    assert all(outcome.artifact is None for outcome in built.outcomes)
    assert {
        record.engine
        for record in repository.records.values()
        if record.state is EngineArtifactState.FAILED
    } == set(ALL_MCP_ENGINES)


@pytest.mark.asyncio
async def test_kernel_searches_in_parallel_but_preserves_provider_order(tmp_path: Path) -> None:
    started: list[str] = []
    both_started = asyncio.Event()
    first = _ConcurrentProvider("first", started, both_started)
    second = _ConcurrentProvider("second", started, both_started, failure=True)
    version_id = uuid.UUID(int=1)
    artifact = lambda engine: ArtifactReference(  # noqa: E731
        version_id, engine, tmp_path, "0" * 64
    )
    kernel = McpProviderKernel(
        (first, second),
        IsolatedWorkspaceManager(tmp_path / "workspaces"),
        InMemoryEngineArtifactRepository(),
    )

    result = await kernel.search_all(
        {"first": artifact("first"), "second": artifact("second")}, "java"
    )

    assert set(started) == {"first", "second"}
    assert tuple(item.engine for item in result.outcomes) == ("first", "second")
    assert result.degraded_engines == ("second",)
