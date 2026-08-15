from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, cast

import httpx

from app.retrieval.domain import GeneratedParagraph, LlmContext


class ProviderError(RuntimeError):
    pass


class LlmProvider(Protocol):
    @property
    def model_id(self) -> str: ...

    async def generate(
        self,
        question: str,
        contexts: Sequence[LlmContext],
    ) -> tuple[GeneratedParagraph, ...]: ...


class EmbeddingProvider(Protocol):
    @property
    def model_id(self) -> str: ...

    async def embed(self, texts: Sequence[str]) -> tuple[tuple[float, ...], ...]: ...


@dataclass(slots=True)
class DeterministicFakeEmbeddingProvider:
    model_id: str = "fake-embedding-v1"
    dimensions: int = 16

    async def embed(self, texts: Sequence[str]) -> tuple[tuple[float, ...], ...]:
        vectors: list[tuple[float, ...]] = []
        for text in texts:
            values: list[float] = []
            counter = 0
            while len(values) < self.dimensions:
                block = hashlib.sha256(f"{counter}:{text}".encode()).digest()
                values.extend((byte / 127.5) - 1.0 for byte in block)
                counter += 1
            vectors.append(tuple(values[: self.dimensions]))
        return tuple(vectors)


@dataclass(slots=True)
class DeterministicFakeLlmProvider:
    model_id: str = "fake-llm-v1"
    last_contexts: tuple[LlmContext, ...] = field(default=(), init=False)

    async def generate(
        self,
        question: str,
        contexts: Sequence[LlmContext],
    ) -> tuple[GeneratedParagraph, ...]:
        del question
        self.last_contexts = tuple(contexts)
        if not contexts:
            return ()
        first = contexts[0]
        return (
            GeneratedParagraph(
                text=f"근거에 따르면 {first.claim}",
                citation_ids=(first.citation_id,),
            ),
        )


class OpenAICompatibleProvider:
    """Small HTTP provider for OpenAI-compatible Responses and embeddings APIs."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str | None,
        llm_model: str,
        embedding_model: str,
        timeout_seconds: float = 60.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model_id = llm_model
        self.embedding_model_id = embedding_model
        self.timeout_seconds = timeout_seconds
        self.client = client

    async def generate(
        self,
        question: str,
        contexts: Sequence[LlmContext],
    ) -> tuple[GeneratedParagraph, ...]:
        context_payload = [
            {
                "citationId": str(context.citation_id),
                "evidenceId": str(context.evidence_id),
                "claim": context.claim,
                "snippet": context.snippet,
                "path": context.path,
                "heading": context.heading,
            }
            for context in contexts
        ]
        schema = {
            "type": "object",
            "additionalProperties": False,
            "required": ["paragraphs"],
            "properties": {
                "paragraphs": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["text", "citationIds"],
                        "properties": {
                            "text": {"type": "string", "minLength": 1},
                            "citationIds": {
                                "type": "array",
                                "minItems": 1,
                                "items": {"type": "string", "format": "uuid"},
                            },
                        },
                    },
                }
            },
        }
        body = {
            "model": self.model_id,
            "store": False,
            "input": [
                {
                    "role": "system",
                    "content": [
                        {
                            "type": "input_text",
                            "text": (
                                "Answer only from the supplied evidence. Every factual paragraph "
                                "must cite supplied citationId values. Preserve conflicts."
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
                                {"question": question, "evidence": context_payload},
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
                    "name": "cited_answer",
                    "strict": True,
                    "schema": schema,
                }
            },
        }
        response = await self._post("responses", body)
        text = self._response_text(response)
        try:
            document = cast(dict[str, Any], json.loads(text))
            raw_paragraphs = cast(list[dict[str, Any]], document["paragraphs"])
            return tuple(
                GeneratedParagraph(
                    text=str(paragraph["text"]),
                    citation_ids=tuple(
                        uuid.UUID(str(citation_id))
                        for citation_id in cast(list[object], paragraph["citationIds"])
                    ),
                )
                for paragraph in raw_paragraphs
            )
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
            raise ProviderError("Responses API returned an invalid cited answer") from error

    async def embed(self, texts: Sequence[str]) -> tuple[tuple[float, ...], ...]:
        response = await self._post(
            "embeddings",
            {"model": self.embedding_model_id, "input": list(texts)},
        )
        try:
            rows = sorted(
                cast(list[dict[str, Any]], response["data"]),
                key=lambda item: int(item["index"]),
            )
            return tuple(
                tuple(
                    float(cast(float | int | str, value))
                    for value in cast(list[object], row["embedding"])
                )
                for row in rows
            )
        except (KeyError, TypeError, ValueError) as error:
            raise ProviderError("Embeddings API returned an invalid vector payload") from error

    async def _post(self, endpoint: str, body: dict[str, Any]) -> dict[str, Any]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        owns_client = self.client is None
        client = self.client or httpx.AsyncClient(timeout=self.timeout_seconds)
        try:
            response = await client.post(
                f"{self.base_url}/{endpoint}",
                headers=headers,
                json=body,
            )
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict):
                raise ProviderError("Provider returned a non-object JSON response")
            return cast(dict[str, Any], payload)
        except (httpx.HTTPError, ValueError) as error:
            raise ProviderError(f"Provider request to {endpoint} failed") from error
        finally:
            if owns_client:
                await client.aclose()

    @staticmethod
    def _response_text(response: dict[str, Any]) -> str:
        direct = response.get("output_text")
        if isinstance(direct, str):
            return direct
        for output in cast(list[dict[str, Any]], response.get("output", [])):
            for content in cast(list[dict[str, Any]], output.get("content", [])):
                if content.get("type") == "output_text" and isinstance(content.get("text"), str):
                    return cast(str, content["text"])
        raise ProviderError("Responses API response did not contain output text")


@dataclass(slots=True)
class OpenAIEmbeddingProvider:
    provider: OpenAICompatibleProvider

    @property
    def model_id(self) -> str:
        return self.provider.embedding_model_id

    async def embed(self, texts: Sequence[str]) -> tuple[tuple[float, ...], ...]:
        return await self.provider.embed(texts)
