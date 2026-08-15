from __future__ import annotations

import math
import time
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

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


def _mapping(value: object, operation: str) -> Mapping[str, Any]:
    if not isinstance(value, dict):
        raise ProviderProtocolError(f"provider {operation} result must be an object")
    return value


class CircuitBreaker:
    def __init__(self, *, failure_threshold: int = 3, cooldown_seconds: float = 30.0) -> None:
        self.failure_threshold = failure_threshold
        self.cooldown_seconds = cooldown_seconds
        self.failures = 0
        self.opened_at: float | None = None

    @property
    def is_open(self) -> bool:
        if self.opened_at is None:
            return False
        if time.monotonic() - self.opened_at >= self.cooldown_seconds:
            self.opened_at = None
            self.failures = 0
            return False
        return True

    def success(self) -> None:
        self.failures = 0
        self.opened_at = None

    def failure(self) -> None:
        self.failures += 1
        if self.failures >= self.failure_threshold:
            self.opened_at = time.monotonic()


class StdioMcpAdapter:
    """Provider-neutral adapter over the common stdio JSON-RPC contract."""

    def __init__(
        self,
        config: ProviderProcessConfig,
        lock: McpLock,
        workspaces: IsolatedWorkspaceManager,
        *,
        failure_threshold: int = 3,
        cooldown_seconds: float = 30.0,
    ) -> None:
        lock.validate(config)
        self._config = config
        self._workspaces = workspaces
        self._supervisor = StdioJsonRpcSupervisor(config)
        self._breaker = CircuitBreaker(
            failure_threshold=failure_threshold, cooldown_seconds=cooldown_seconds
        )

    @property
    def engine(self) -> str:
        return self._config.engine

    async def _request(self, method: str, params: Mapping[str, object], timeout: float) -> object:
        if self._breaker.is_open:
            raise CircuitOpenError(f"provider {self.engine} circuit is open")
        try:
            result = await self._supervisor.request(method, params, timeout_seconds=timeout)
        except Exception:
            self._breaker.failure()
            raise
        self._breaker.success()
        return result

    async def capabilities(self) -> ProviderCapabilities:
        result = _mapping(
            await self._request("capabilities", {}, self._config.startup_timeout_seconds),
            "capabilities",
        )
        operations = result.get("operations")
        if not isinstance(operations, list) or not all(
            isinstance(operation, str) for operation in operations
        ):
            raise ProviderProtocolError("provider capabilities operations must be strings")
        return ProviderCapabilities(self.engine, self._config.version, tuple(operations))

    async def build(self, group_version: uuid.UUID, isolated_workspace: Path) -> ArtifactReference:
        result = _mapping(
            await self._request(
                "build",
                {
                    "groupVersion": str(group_version),
                    "isolatedWorkspace": str(isolated_workspace),
                },
                self._config.benchmark_timeout_seconds,
            ),
            "build",
        )
        raw_location = result.get("location")
        if not isinstance(raw_location, str) or not raw_location:
            raise ProviderProtocolError("provider build result requires a location")
        requested_location = Path(raw_location)
        if not requested_location.is_absolute():
            requested_location = isolated_workspace.parent / requested_location
        location = self._workspaces.validate_artifact(isolated_workspace, requested_location)
        checksum = self._workspaces.checksum(location)
        raw_metadata = result.get("metadata", {})
        if not isinstance(raw_metadata, dict):
            raise ProviderProtocolError("provider artifact metadata must be an object")
        metadata: dict[str, object] = {str(key): value for key, value in raw_metadata.items()}
        return ArtifactReference(group_version, self.engine, location, checksum, metadata)

    async def search(
        self, artifact: ArtifactReference, query: str
    ) -> Sequence[NormalizedSearchResult]:
        if artifact.engine != self.engine:
            raise ProviderProtocolError("artifact engine does not match adapter")
        workspace = self._workspaces.workspace_for(artifact.group_version_id, self.engine)
        self._workspaces.validate_artifact(workspace, artifact.location)
        if self._workspaces.checksum(artifact.location) != artifact.checksum:
            raise ProviderProtocolError("immutable provider artifact checksum changed")
        started = time.monotonic()
        raw = await self._request(
            "search",
            {"artifact": str(artifact.location), "query": query},
            self._config.query_timeout_seconds,
        )
        latency_ms = (time.monotonic() - started) * 1000
        if not isinstance(raw, list):
            raise ProviderProtocolError("provider search result must be a list")
        if self._workspaces.checksum(artifact.location) != artifact.checksum:
            raise ProviderProtocolError("provider mutated immutable artifact during search")

        normalized: list[NormalizedSearchResult] = []
        seen: set[uuid.UUID] = set()
        for value in raw:
            if len(normalized) >= self._config.max_results:
                break
            item = _mapping(value, "search")
            try:
                chunk_id = uuid.UUID(str(item["chunkId"]))
            except (KeyError, ValueError, TypeError) as exc:
                raise ProviderProtocolError("provider returned an invalid chunkId") from exc
            if chunk_id in seen:
                continue
            seen.add(chunk_id)
            native_score_value = item.get("nativeScore")
            if native_score_value is not None and (
                not isinstance(native_score_value, (int, float))
                or isinstance(native_score_value, bool)
                or not math.isfinite(float(native_score_value))
            ):
                raise ProviderProtocolError("provider returned an invalid nativeScore")
            score_kind = item.get("scoreKind")
            matched_reason = item.get("matchedReason")
            if not isinstance(score_kind, str) or not isinstance(matched_reason, str):
                raise ProviderProtocolError("provider search diagnostics must be strings")
            normalized.append(
                NormalizedSearchResult(
                    chunk_id=chunk_id,
                    engine=self.engine,
                    rank=len(normalized) + 1,
                    native_score=(
                        float(native_score_value) if native_score_value is not None else None
                    ),
                    score_kind=score_kind[:80],
                    matched_reason=matched_reason[:500],
                    latency_ms=latency_ms,
                )
            )
        return tuple(normalized)

    async def health(self) -> ProviderHealth:
        if self._breaker.is_open:
            return ProviderHealth(self.engine, False, True, "circuit open")
        try:
            result = _mapping(
                await self._request("health", {}, self._config.startup_timeout_seconds), "health"
            )
        except Exception as exc:
            return ProviderHealth(self.engine, False, self._breaker.is_open, str(exc))
        healthy = result.get("healthy") is True
        return ProviderHealth(self.engine, healthy, False, None if healthy else "unhealthy")

    async def destroy(self, artifact: ArtifactReference) -> None:
        if artifact.engine != self.engine:
            raise ProviderProtocolError("artifact engine does not match adapter")
        workspace = self._workspaces.workspace_for(artifact.group_version_id, self.engine)
        self._workspaces.validate_artifact(workspace, artifact.location)
        try:
            await self._request(
                "destroy",
                {"artifact": str(artifact.location)},
                self._config.query_timeout_seconds,
            )
        finally:
            self._workspaces.destroy(workspace)

    async def close(self) -> None:
        await self._supervisor.close()
