from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from app.compiler.markdown import normalize_text


class EmbeddingProvider(Protocol):
    model_id: str

    def embed(self, texts: Sequence[str]) -> tuple[tuple[float, ...], ...]: ...


@dataclass(frozen=True, slots=True)
class ExtractionContext:
    path: str
    heading: str | None
    content: str
    source_text: str


@dataclass(frozen=True, slots=True)
class ExtractedClaim:
    subject: str
    predicate: str
    object: str
    quote: str
    entity_type: str = "concept"
    entailment: float = 1.0


class ExtractionProvider(Protocol):
    model_id: str
    prompt_version: str

    def extract(self, context: ExtractionContext) -> tuple[ExtractedClaim, ...]: ...


class DeterministicFakeEmbeddingProvider:
    """A stable hashed bag-of-words embedding suitable for CI and dedup tests."""

    model_id = "fake-embedding-v1"

    def __init__(self, dimensions: int = 64) -> None:
        if dimensions <= 0:
            raise ValueError("dimensions must be positive")
        self.dimensions = dimensions

    def embed(self, texts: Sequence[str]) -> tuple[tuple[float, ...], ...]:
        vectors: list[tuple[float, ...]] = []
        for text in texts:
            values = [0.0] * self.dimensions
            words = re.findall(r"[\w.-]+", normalize_text(text).casefold())
            for word in words:
                digest = hashlib.sha256(word.encode("utf-8")).digest()
                bucket = int.from_bytes(digest[:4], "big") % self.dimensions
                sign = 1.0 if digest[4] & 1 else -1.0
                values[bucket] += sign
            magnitude = math.sqrt(sum(value * value for value in values))
            if magnitude:
                values = [value / magnitude for value in values]
            vectors.append(tuple(values))
        return tuple(vectors)


class DeterministicFakeExtractionProvider:
    """Deterministic extraction with an optional per-path CI script."""

    model_id = "fake-extractor-v1"
    prompt_version = "extractor-v1"
    _explicit = re.compile(
        r"^CLAIM(?:\[(?P<type>[^\]]+)\])?:\s*"
        r"(?P<subject>[^|]+)\|(?P<predicate>[^|]+)\|(?P<object>[^:]+?)\s*::\s*(?P<quote>.+)$",
        re.IGNORECASE,
    )
    _requires_java = re.compile(
        r"(?P<quote>(?P<subject>[A-Za-z][A-Za-z0-9 _.-]{0,100}?)\s+"
        r"(?:requires|must use)\s+(?P<object>Java\s+\d+)[^.\n]*(?:\.|$))",
        re.IGNORECASE,
    )
    _korean_java = re.compile(
        r"(?P<quote>(?P<subject>[^\s]{1,100}?)(?:은|는|이|가)\s*"
        r"(?P<object>Java\s*\d+)(?:을|를)?\s*(?:필요로 한다|요구한다)[^.\n]*(?:\.|$))",
        re.IGNORECASE,
    )

    def __init__(self, scripted: Mapping[str, Sequence[ExtractedClaim]] | None = None) -> None:
        self._scripted = {
            path: tuple(claims) for path, claims in (scripted.items() if scripted else ())
        }

    def extract(self, context: ExtractionContext) -> tuple[ExtractedClaim, ...]:
        scripted = self._scripted.get(context.path)
        if scripted is not None:
            return scripted
        extracted: list[ExtractedClaim] = []
        for line in context.source_text.splitlines():
            match = self._explicit.match(line.strip())
            if match:
                extracted.append(
                    ExtractedClaim(
                        subject=match.group("subject").strip(),
                        predicate=match.group("predicate").strip(),
                        object=match.group("object").strip(),
                        quote=match.group("quote").strip(),
                        entity_type=(match.group("type") or "concept").strip(),
                    )
                )
        for pattern in (self._requires_java, self._korean_java):
            for match in pattern.finditer(context.source_text):
                extracted.append(
                    ExtractedClaim(
                        subject=match.group("subject").strip(),
                        predicate="requires",
                        object=match.group("object").strip(),
                        quote=match.group("quote").strip(),
                        entity_type="system",
                    )
                )
        unique: dict[tuple[str, str, str, str], ExtractedClaim] = {}
        for claim in extracted:
            key = (
                normalize_text(claim.subject).casefold(),
                normalize_text(claim.predicate).casefold(),
                normalize_text(claim.object).casefold(),
                normalize_text(claim.quote),
            )
            unique[key] = claim
        return tuple(unique[key] for key in sorted(unique))
