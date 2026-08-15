from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from app.mcp.types import ArtifactReference, SearchSummary
from app.retrieval.domain import McpCandidate


@dataclass(frozen=True, slots=True)
class McpSearchBatch:
    """Independent engine rankings plus engines that could not answer."""

    ranked_lists: tuple[tuple[McpCandidate, ...], ...]
    degraded_engines: tuple[str, ...] = ()


class McpSearchSource(Protocol):
    async def search(
        self,
        version_id: uuid.UUID,
        query: str,
        *,
        limit: int,
    ) -> McpSearchBatch: ...


class McpSearchAdapter(Protocol):
    """Search-only view of the provider-kernel adapter contract."""

    engine: str

    async def search(
        self,
        version_id: uuid.UUID,
        query: str,
        *,
        limit: int,
    ) -> Sequence[McpCandidate]: ...


@dataclass(slots=True)
class StaticMcpAdapter:
    engine: str
    candidates: tuple[McpCandidate, ...] = ()
    failure: Exception | None = None

    async def search(
        self,
        version_id: uuid.UUID,
        query: str,
        *,
        limit: int,
    ) -> Sequence[McpCandidate]:
        del version_id, query
        if self.failure is not None:
            raise self.failure
        return tuple(sorted(self.candidates, key=lambda item: item.rank)[:limit])


@dataclass(slots=True)
class AdapterMcpSearchSource:
    """Compatibility source for independently injected search adapters."""

    adapters: tuple[McpSearchAdapter, ...]

    async def search(
        self,
        version_id: uuid.UUID,
        query: str,
        *,
        limit: int,
    ) -> McpSearchBatch:
        raw = await asyncio.gather(
            *(adapter.search(version_id, query, limit=limit) for adapter in self.adapters),
            return_exceptions=True,
        )
        results: list[tuple[McpCandidate, ...]] = []
        degraded: list[str] = []
        for adapter, result in zip(self.adapters, raw, strict=True):
            if isinstance(result, BaseException):
                degraded.append(adapter.engine)
                continue
            results.append(tuple(sorted(result, key=lambda item: item.rank)[:limit]))
        return McpSearchBatch(tuple(results), tuple(degraded))


class McpKernel(Protocol):
    async def search_all(
        self,
        artifacts: Mapping[str, ArtifactReference],
        query: str,
    ) -> SearchSummary: ...


ArtifactResolver = Callable[[uuid.UUID], Awaitable[Mapping[str, ArtifactReference]]]


@dataclass(slots=True)
class KernelMcpSearchSource:
    """Binds the provider kernel to immutable artifacts for a pinned version."""

    kernel: McpKernel
    artifacts_for_version: ArtifactResolver

    async def search(
        self,
        version_id: uuid.UUID,
        query: str,
        *,
        limit: int,
    ) -> McpSearchBatch:
        artifacts = await self.artifacts_for_version(version_id)
        summary = await self.kernel.search_all(artifacts, query)
        ranked_lists = tuple(
            tuple(sorted(outcome.results, key=lambda item: item.rank)[:limit])
            for outcome in summary.outcomes
            if outcome.error is None
        )
        return McpSearchBatch(ranked_lists, summary.degraded_engines)
