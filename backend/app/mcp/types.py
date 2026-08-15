from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True, slots=True)
class ProviderProcessConfig:
    """Pinned, explicit process configuration for one provider.

    ``artifact_path`` is the checked payload recorded by ``mcp-lock.json``.  It
    can differ from ``argv[0]`` for an interpreted, controlled artifact.
    """

    engine: str
    version: str
    argv: tuple[str, ...]
    artifact_path: Path
    artifact_integrity: str | None = None
    environment: Mapping[str, str] = field(default_factory=dict)
    startup_timeout_seconds: float = 30.0
    query_timeout_seconds: float = 60.0
    benchmark_timeout_seconds: float = 300.0
    max_stdout_bytes: int = 1_048_576
    max_stderr_bytes: int = 65_536
    max_results: int = 40


@dataclass(frozen=True, slots=True)
class ProviderCapabilities:
    engine: str
    version: str
    operations: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ProviderHealth:
    engine: str
    healthy: bool
    circuit_open: bool = False
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class ArtifactReference:
    group_version_id: uuid.UUID
    engine: str
    location: Path
    checksum: str
    metadata: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class NormalizedSearchResult:
    """Portable result shape; ``native_score`` remains engine-local."""

    chunk_id: uuid.UUID
    engine: str
    rank: int
    native_score: float | None
    score_kind: str
    matched_reason: str
    latency_ms: float


@dataclass(frozen=True, slots=True)
class ProviderBuildOutcome:
    engine: str
    artifact: ArtifactReference | None
    error: str | None = None


@dataclass(frozen=True, slots=True)
class BuildSummary:
    outcomes: tuple[ProviderBuildOutcome, ...]
    degraded_engines: tuple[str, ...]
    baseline_available: bool = True


@dataclass(frozen=True, slots=True)
class ProviderSearchOutcome:
    engine: str
    results: tuple[NormalizedSearchResult, ...]
    error: str | None = None


@dataclass(frozen=True, slots=True)
class SearchSummary:
    """Independent ranked lists intentionally without a combined score."""

    outcomes: tuple[ProviderSearchOutcome, ...]
    degraded_engines: tuple[str, ...]
    baseline_available: bool = True

    def ranked_lists(self) -> Mapping[str, tuple[NormalizedSearchResult, ...]]:
        return {outcome.engine: outcome.results for outcome in self.outcomes}


class McpProvider(Protocol):
    @property
    def engine(self) -> str: ...

    async def capabilities(self) -> ProviderCapabilities: ...

    async def build(
        self, group_version: uuid.UUID, isolated_workspace: Path
    ) -> ArtifactReference: ...

    async def search(
        self, artifact: ArtifactReference, query: str
    ) -> Sequence[NormalizedSearchResult]: ...

    async def health(self) -> ProviderHealth: ...

    async def destroy(self, artifact: ArtifactReference) -> None: ...

    async def close(self) -> None: ...
