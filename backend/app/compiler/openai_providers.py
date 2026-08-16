from __future__ import annotations

import json
import math
from collections.abc import Sequence
from typing import Any, cast

import httpx

from app.compiler.markdown import normalize_text
from app.compiler.providers import (
    EmbeddingProvider,
    ExtractedClaim,
    ExtractionContext,
    ExtractionProvider,
)


class CompilerProviderError(RuntimeError):
    pass


class _OpenAICompilerClient:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        timeout_seconds: float,
        client: httpx.Client | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds
        self.client = client

    def post(self, endpoint: str, body: dict[str, object]) -> dict[str, Any]:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        owns_client = self.client is None
        client = self.client or httpx.Client(timeout=self.timeout_seconds)
        try:
            response = client.post(f"{self.base_url}/{endpoint}", headers=headers, json=body)
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict):
                raise CompilerProviderError("compiler provider returned non-object JSON")
            return cast(dict[str, Any], payload)
        except (httpx.HTTPError, ValueError) as exc:
            raise CompilerProviderError(f"compiler provider request to {endpoint} failed") from exc
        finally:
            if owns_client:
                client.close()


def _response_text(payload: dict[str, Any]) -> str:
    if isinstance(payload.get("output_text"), str):
        return cast(str, payload["output_text"])
    for output in cast(list[dict[str, Any]], payload.get("output", [])):
        for content in cast(list[dict[str, Any]], output.get("content", [])):
            if content.get("type") == "output_text" and isinstance(content.get("text"), str):
                return cast(str, content["text"])
    raise CompilerProviderError("Responses API result has no output text")


class OpenAICompilerEmbeddingProvider(EmbeddingProvider):
    """Bounded synchronous embedding adapter used inside the CPU worker thread.

    Long notes are split deterministically and reduced to a normalized weighted
    mean. API batches are bounded, preserve input order, and are never retried
    with a different payload.
    """

    def __init__(
        self,
        client: _OpenAICompilerClient,
        model_id: str,
        *,
        batch_size: int = 64,
        max_chars: int = 6_000,
    ) -> None:
        self.client = client
        self.model_id = model_id
        self.batch_size = batch_size
        self.max_chars = max_chars

    def embed(self, texts: Sequence[str]) -> tuple[tuple[float, ...], ...]:
        pieces: list[str] = []
        owners: list[tuple[int, int]] = []
        for owner, text in enumerate(texts):
            normalized = normalize_text(text)
            chunks = self._split(normalized) or ("",)
            for chunk in chunks:
                pieces.append(chunk)
                owners.append((owner, max(1, len(chunk))))
        vectors: list[tuple[float, ...]] = []
        for start in range(0, len(pieces), self.batch_size):
            batch = pieces[start : start + self.batch_size]
            payload = self.client.post("embeddings", {"model": self.model_id, "input": batch})
            try:
                rows = sorted(
                    cast(list[dict[str, Any]], payload["data"]),
                    key=lambda row: int(row["index"]),
                )
                parsed = tuple(
                    tuple(
                        float(cast(float | int | str, value))
                        for value in cast(list[object], row["embedding"])
                    )
                    for row in rows
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise CompilerProviderError("invalid compiler embedding response") from exc
            if len(parsed) != len(batch):
                raise CompilerProviderError("compiler embedding count mismatch")
            vectors.extend(parsed)
        if not texts:
            return ()
        dimensions = len(vectors[0]) if vectors else 0
        if dimensions == 0 or any(len(vector) != dimensions for vector in vectors):
            raise CompilerProviderError("compiler embeddings have inconsistent dimensions")
        accumulators = [[0.0] * dimensions for _ in texts]
        weights = [0] * len(texts)
        for vector, (owner, weight) in zip(vectors, owners, strict=True):
            weights[owner] += weight
            for index, value in enumerate(vector):
                if not math.isfinite(value):
                    raise CompilerProviderError("compiler embedding contains non-finite values")
                accumulators[owner][index] += value * weight
        result: list[tuple[float, ...]] = []
        for accumulator, total in zip(accumulators, weights, strict=True):
            averaged = [value / total for value in accumulator]
            magnitude = math.sqrt(sum(value * value for value in averaged))
            result.append(
                tuple(value / magnitude for value in averaged) if magnitude else tuple(averaged)
            )
        return tuple(result)

    def _split(self, text: str) -> tuple[str, ...]:
        if len(text) <= self.max_chars:
            return (text,)
        return tuple(
            text[start : start + self.max_chars] for start in range(0, len(text), self.max_chars)
        )


class OpenAICompilerExtractionProvider(ExtractionProvider):
    prompt_version = "extractor-responses-v1"

    def __init__(self, client: _OpenAICompilerClient, model_id: str) -> None:
        self.client = client
        self.model_id = model_id

    def extract(self, context: ExtractionContext) -> tuple[ExtractedClaim, ...]:
        schema: dict[str, object] = {
            "type": "object",
            "additionalProperties": False,
            "required": ["claims"],
            "properties": {
                "claims": {
                    "type": "array",
                    "maxItems": 64,
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": [
                            "subject",
                            "predicate",
                            "object",
                            "quote",
                            "entityType",
                            "entailment",
                        ],
                        "properties": {
                            "subject": {"type": "string"},
                            "predicate": {"type": "string"},
                            "object": {"type": "string"},
                            "quote": {"type": "string"},
                            "entityType": {"type": "string"},
                            "entailment": {"type": "number", "minimum": 0, "maximum": 1},
                        },
                    },
                }
            },
        }
        payload = self.client.post(
            "responses",
            {
                "model": self.model_id,
                "store": False,
                "input": [
                    {
                        "role": "system",
                        "content": [
                            {
                                "type": "input_text",
                                "text": (
                                    "Extract atomic factual claims. quote must exactly occur in "
                                    "sourceText. Return no inferred or unsupported fact."
                                ),
                            }
                        ],
                    },
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "input_text",
                                "text": json.dumps(
                                    {
                                        "path": context.path,
                                        "heading": context.heading,
                                        "sourceText": context.source_text,
                                    },
                                    ensure_ascii=False,
                                    separators=(",", ":"),
                                ),
                            }
                        ],
                    },
                ],
                "text": {
                    "format": {
                        "type": "json_schema",
                        "name": "canonical_claim_extraction",
                        "strict": True,
                        "schema": schema,
                    }
                },
            },
        )
        try:
            document = cast(dict[str, Any], json.loads(_response_text(payload)))
            claims = cast(list[dict[str, object]], document["claims"])
            if len(claims) > 64:
                raise ValueError("claim limit exceeded")
            return tuple(
                ExtractedClaim(
                    subject=str(item["subject"]),
                    predicate=str(item["predicate"]),
                    object=str(item["object"]),
                    quote=str(item["quote"]),
                    entity_type=str(item["entityType"]),
                    entailment=float(cast(float | int | str, item["entailment"])),
                )
                for item in claims
            )
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise CompilerProviderError("invalid compiler extraction response") from exc


def openai_compiler_providers(
    *,
    base_url: str,
    api_key: str,
    llm_model: str,
    embedding_model: str,
    timeout_seconds: float,
    batch_size: int,
    max_chars: int,
    client: httpx.Client | None = None,
) -> tuple[EmbeddingProvider, ExtractionProvider]:
    shared = _OpenAICompilerClient(
        base_url=base_url,
        api_key=api_key,
        timeout_seconds=timeout_seconds,
        client=client,
    )
    return (
        OpenAICompilerEmbeddingProvider(
            shared, embedding_model, batch_size=batch_size, max_chars=max_chars
        ),
        OpenAICompilerExtractionProvider(shared, llm_model),
    )
