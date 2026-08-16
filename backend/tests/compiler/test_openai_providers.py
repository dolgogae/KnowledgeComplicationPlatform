from __future__ import annotations

import json

import httpx

from app.compiler.openai_providers import openai_compiler_providers
from app.compiler.providers import ExtractionContext


def test_openai_compiler_providers_batch_and_aggregate_deterministically() -> None:
    requests: list[tuple[str, dict[str, object]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body: dict[str, object] = json.loads(request.content)
        requests.append((request.url.path, body))
        inputs = body["input"]
        assert isinstance(inputs, list)
        return httpx.Response(
            200,
            json={
                "data": [
                    {"index": index, "embedding": [float(len(value)), 1.0]}
                    for index, value in enumerate(inputs)
                ]
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        embedding, _ = openai_compiler_providers(
            base_url="https://provider.test/v1/",
            api_key="secret",
            llm_model="gpt-test",
            embedding_model="embed-test",
            timeout_seconds=5,
            batch_size=2,
            max_chars=1_000,
            client=client,
        )
        vectors = embedding.embed(("a" * 2_100, "short"))

    assert len(vectors) == 2
    assert all(len(vector) == 2 for vector in vectors)
    assert [len(body["input"]) for _, body in requests] == [2, 2]
    assert all(path == "/v1/embeddings" for path, _ in requests)


def test_openai_compiler_extraction_uses_strict_responses_contract() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "output_text": json.dumps(
                    {
                        "claims": [
                            {
                                "subject": "Build service",
                                "predicate": "requires",
                                "object": "Java 17",
                                "quote": "Build service requires Java 17.",
                                "entityType": "system",
                                "entailment": 0.95,
                            }
                        ]
                    }
                )
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        _, extraction = openai_compiler_providers(
            base_url="https://provider.test/v1",
            api_key="secret",
            llm_model="gpt-test",
            embedding_model="embed-test",
            timeout_seconds=5,
            batch_size=2,
            max_chars=1_000,
            client=client,
        )
        claims = extraction.extract(
            ExtractionContext(
                "runtime.md",
                "Runtime",
                "Build service requires Java 17.",
                "Build service requires Java 17.",
            )
        )

    assert claims[0].quote == "Build service requires Java 17."
    assert captured["model"] == "gpt-test"
    assert captured["store"] is False
    text_format = captured["text"]
    assert isinstance(text_format, dict)
    assert text_format["format"]["type"] == "json_schema"  # type: ignore[index]
