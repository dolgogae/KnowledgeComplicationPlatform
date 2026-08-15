from __future__ import annotations

import uuid
from collections.abc import Mapping
from pathlib import Path

import pytest

from app.mcp.types import (
    ArtifactReference,
    NormalizedSearchResult,
    ProviderSearchOutcome,
    SearchSummary,
)
from app.retrieval.mcp import KernelMcpSearchSource


class RecordingKernel:
    def __init__(self, summary: SearchSummary) -> None:
        self.summary = summary
        self.artifacts: Mapping[str, ArtifactReference] = {}
        self.query = ""

    async def search_all(
        self,
        artifacts: Mapping[str, ArtifactReference],
        query: str,
    ) -> SearchSummary:
        self.artifacts = artifacts
        self.query = query
        return self.summary


@pytest.mark.asyncio
async def test_kernel_bridge_preserves_independent_rankings_and_degradation() -> None:
    version_id = uuid.UUID(int=1)
    artifact = ArtifactReference(version_id, "obsidian-mcp", Path("/artifact"), "sha256")
    results = tuple(
        NormalizedSearchResult(
            chunk_id=uuid.UUID(int=index),
            engine="obsidian-mcp",
            rank=index,
            native_score=float(100 - index),
            score_kind="engine-local",
            matched_reason="lexical",
            latency_ms=1,
        )
        for index in (2, 1)
    )
    kernel = RecordingKernel(
        SearchSummary(
            outcomes=(
                ProviderSearchOutcome("obsidian-mcp", results),
                ProviderSearchOutcome("arrowhead", (), "offline"),
            ),
            degraded_engines=("arrowhead",),
        )
    )

    async def artifacts_for_version(
        selected_version_id: uuid.UUID,
    ) -> Mapping[str, ArtifactReference]:
        assert selected_version_id == version_id
        return {artifact.engine: artifact}

    source = KernelMcpSearchSource(kernel, artifacts_for_version)
    batch = await source.search(version_id, "java runtime", limit=1)

    assert kernel.artifacts == {artifact.engine: artifact}
    assert kernel.query == "java runtime"
    assert batch.degraded_engines == ("arrowhead",)
    assert len(batch.ranked_lists) == 1
    assert [item.rank for item in batch.ranked_lists[0]] == [1]
    assert batch.ranked_lists[0][0].native_score == 99.0
