from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Protocol

from app.db.enums import EngineArtifactState
from app.mcp.errors import ImmutableArtifactError
from app.mcp.types import ArtifactReference


@dataclass(frozen=True, slots=True)
class EngineArtifactRecord:
    group_version_id: uuid.UUID
    engine: str
    state: EngineArtifactState
    checksum: str | None = None
    location: Path | None = None
    build_metadata: Mapping[str, object] = field(default_factory=dict)
    failure_detail: str | None = None


class EngineArtifactRepository(Protocol):
    async def begin(self, group_version_id: uuid.UUID, engine: str) -> None: ...

    async def ready(self, artifact: ArtifactReference) -> None: ...

    async def failed(self, group_version_id: uuid.UUID, engine: str, detail: str) -> None: ...

    async def destroyed(self, group_version_id: uuid.UUID, engine: str) -> None: ...


class InMemoryEngineArtifactRepository:
    """Strict reference repository used by the compiler boundary and tests."""

    def __init__(self) -> None:
        self.records: dict[tuple[uuid.UUID, str], EngineArtifactRecord] = {}

    async def begin(self, group_version_id: uuid.UUID, engine: str) -> None:
        key = (group_version_id, engine)
        if key in self.records:
            raise ImmutableArtifactError(f"artifact record already exists for {engine}")
        self.records[key] = EngineArtifactRecord(
            group_version_id, engine, EngineArtifactState.BUILDING
        )

    async def ready(self, artifact: ArtifactReference) -> None:
        key = (artifact.group_version_id, artifact.engine)
        current = self.records[key]
        if current.state is not EngineArtifactState.BUILDING:
            raise ImmutableArtifactError("terminal artifact record cannot be modified")
        self.records[key] = replace(
            current,
            state=EngineArtifactState.READY,
            checksum=artifact.checksum,
            location=artifact.location,
            build_metadata=artifact.metadata,
        )

    async def failed(self, group_version_id: uuid.UUID, engine: str, detail: str) -> None:
        key = (group_version_id, engine)
        current = self.records[key]
        if current.state is not EngineArtifactState.BUILDING:
            raise ImmutableArtifactError("terminal artifact record cannot be modified")
        self.records[key] = replace(
            current, state=EngineArtifactState.FAILED, failure_detail=detail[:2000]
        )

    async def destroyed(self, group_version_id: uuid.UUID, engine: str) -> None:
        key = (group_version_id, engine)
        current = self.records[key]
        if current.state is not EngineArtifactState.READY:
            raise ImmutableArtifactError("only a ready artifact can be explicitly destroyed")
        self.records[key] = replace(current, state=EngineArtifactState.DESTROYED)
