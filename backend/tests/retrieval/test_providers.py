from __future__ import annotations

import json
import uuid

import httpx
import pytest

from app.config import Settings
from app.retrieval.domain import LlmContext
from app.retrieval.providers import (
    DeterministicFakeEmbeddingProvider,
    OpenAICompatibleProvider,
    OpenAIEmbeddingProvider,
)


@pytest.mark.asyncio
async def test_openai_compatible_provider_uses_responses_and_embeddings_contract() -> None:
    requests: list[tuple[str, dict[str, object], str | None]] = []
    citation_id = uuid.UUID(int=1)

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        requests.append((request.url.path, body, request.headers.get("authorization")))
        if request.url.path.endswith("/responses"):
            return httpx.Response(
                200,
                json={
                    "output_text": json.dumps(
                        {"paragraphs": [{"text": "Java 17.", "citationIds": [str(citation_id)]}]}
                    )
                },
            )
        return httpx.Response(
            200,
            json={"data": [{"index": 0, "embedding": [0.1, 0.2, 0.3]}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = OpenAICompatibleProvider(
            base_url="https://provider.test/v1/",
            api_key="secret-value",
            llm_model="gpt-5.6-luna",
            embedding_model="text-embedding-3-small",
            client=client,
        )
        paragraphs = await provider.generate(
            "Which Java?",
            (
                LlmContext(
                    citation_id,
                    citation_id,
                    uuid.UUID(int=2),
                    uuid.UUID(int=3),
                    uuid.UUID(int=4),
                    "Java requires 17",
                    "Java 17 is required.",
                    "java.md",
                    "Runtime",
                ),
            ),
        )
        vectors = await OpenAIEmbeddingProvider(provider).embed(("Which Java?",))

    assert paragraphs[0].citation_ids == (citation_id,)
    assert vectors == ((0.1, 0.2, 0.3),)
    response_path, response_body, authorization = requests[0]
    assert response_path == "/v1/responses"
    assert response_body["model"] == "gpt-5.6-luna"
    assert response_body["store"] is False
    assert response_body["text"]["format"]["type"] == "json_schema"  # type: ignore[index]
    assert authorization == "Bearer secret-value"
    embedding_path, embedding_body, _ = requests[1]
    assert embedding_path == "/v1/embeddings"
    assert embedding_body == {
        "model": "text-embedding-3-small",
        "input": ["Which Java?"],
    }


@pytest.mark.asyncio
async def test_fake_embeddings_are_deterministic_and_ci_is_default() -> None:
    provider = DeterministicFakeEmbeddingProvider(dimensions=8)
    first = await provider.embed(("same", "different"))
    second = await provider.embed(("same", "different"))

    assert first == second
    assert first[0] != first[1]
    assert len(first[0]) == 8
    settings = Settings(_env_file=None)
    assert settings.ai_provider == "fake"
    assert settings.llm_model == "gpt-5.6-luna"
    assert settings.embedding_model == "text-embedding-3-small"
