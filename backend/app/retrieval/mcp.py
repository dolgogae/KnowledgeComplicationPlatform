from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from app.retrieval.domain import McpCandidate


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
