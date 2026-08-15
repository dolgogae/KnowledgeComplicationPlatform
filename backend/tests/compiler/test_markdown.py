from __future__ import annotations

import uuid

from app.compiler.markdown import chunk_markdown, chunk_texts
from app.compiler.providers import DeterministicFakeEmbeddingProvider


def test_markdown_chunking_preserves_heading_lines_and_overlap() -> None:
    tokens = " ".join(f"token-{index}" for index in range(1_000))
    markdown = f"# Runtime\n\n{tokens}\n"
    texts = chunk_texts(markdown)
    provider = DeterministicFakeEmbeddingProvider()
    vectors = provider.embed(texts)
    chunks = chunk_markdown(
        version_id=uuid.UUID(int=1),
        document_id=uuid.UUID(int=2),
        markdown=markdown,
        embedding_by_text=dict(zip(texts, vectors, strict=True)),
    )

    assert [chunk.token_count for chunk in chunks] == [900, 220]
    assert [chunk.source_token_count for chunk in chunks] == [900, 100]
    assert [chunk.overlap_token_count for chunk in chunks] == [0, 120]
    assert all(chunk.heading == "Runtime" for chunk in chunks)
    assert all((chunk.line_start, chunk.line_end) == (3, 3) for chunk in chunks)
    assert chunks[0].content.split()[-120:] == chunks[1].content.split()[:120]
    assert chunks[1].source_text.split()[0] == "token-900"


def test_heading_ancestry_is_attached_to_exact_source_span() -> None:
    markdown = "# Platform\nintro\n\n## Runtime\nBuild service requires Java 17.\n"
    texts = chunk_texts(markdown)
    provider = DeterministicFakeEmbeddingProvider()
    chunks = chunk_markdown(
        version_id=uuid.UUID(int=3),
        document_id=uuid.UUID(int=4),
        markdown=markdown,
        embedding_by_text=dict(zip(texts, provider.embed(texts), strict=True)),
    )

    assert [(chunk.heading, chunk.line_start, chunk.line_end) for chunk in chunks] == [
        ("Platform", 2, 2),
        ("Platform > Runtime", 5, 5),
    ]
