from __future__ import annotations

from dataclasses import replace

import pytest

from app.db.enums import CompileState
from app.retrieval.domain import GeneratedParagraph, LlmContext, McpCandidate, RetrievalVersion
from app.retrieval.errors import RetrievalError
from app.retrieval.mcp import StaticMcpAdapter
from app.retrieval.providers import DeterministicFakeEmbeddingProvider
from app.retrieval.service import RetrievalService
from app.schemas.common import ErrorCode
from app.schemas.knowledge import QueryRequest
from tests.retrieval.conftest import SeededRetrieval, u


class HookLlm:
    model_id = "hook-llm"

    def __init__(self, hook: object | None = None) -> None:
        self.hook = hook
        self.contexts: tuple[LlmContext, ...] = ()

    async def generate(
        self, question: str, contexts: tuple[LlmContext, ...] | list[LlmContext]
    ) -> tuple[GeneratedParagraph, ...]:
        del question
        self.contexts = tuple(contexts)
        if callable(self.hook):
            self.hook()
        return (GeneratedParagraph("answer", (self.contexts[0].citation_id,)),)


class HallucinatingLlm:
    model_id = "hallucinating"

    async def generate(self, question: str, contexts: object) -> tuple[GeneratedParagraph, ...]:
        del question, contexts
        return (GeneratedParagraph("unsupported", (u(9999),)),)


class MissingCitationLlm:
    model_id = "missing-citation"

    async def generate(self, question: str, contexts: object) -> tuple[GeneratedParagraph, ...]:
        del question, contexts
        return (GeneratedParagraph("unsupported", ()),)


@pytest.mark.asyncio
async def test_query_returns_exact_shape_citations_and_conflict(seeded: SeededRetrieval) -> None:
    response = await seeded.service.query("on-prem-devops", QueryRequest(question="Which Java?"))

    assert response.version_id == seeded.version_id
    assert response.policy_epoch == 3
    assert response.answer and response.citations
    assert response.answer[0].citation_ids[0] == response.citations[0].id
    assert len(response.citations[0].snippet) <= 500
    assert response.conflicts[0].conflict_set_id == seeded.conflict_id
    assert {claim.object for claim in response.conflicts[0].claims} == {"17", "21"}
    assert 0 <= response.confidence <= 1
    assert 0 <= response.freshness <= 1


@pytest.mark.asyncio
async def test_conflict_side_is_forced_into_llm_payload(seeded: SeededRetrieval) -> None:
    seeded.repository.set_rankings(
        seeded.version_id,
        "forced",
        fts=(seeded.alice_chunk,),
        semantic=(seeded.alice_chunk,),
    )
    await seeded.service.query("on-prem-devops", QueryRequest(question="forced"))

    assert {context.evidence_id for context in seeded.llm.last_contexts} >= {
        seeded.alice_evidence,
        seeded.bob_evidence,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", [HallucinatingLlm(), MissingCitationLlm()])
async def test_fake_or_missing_citations_are_rejected(
    seeded: SeededRetrieval, provider: object
) -> None:
    service = RetrievalService(
        seeded.repository,
        provider,  # type: ignore[arg-type]
        DeterministicFakeEmbeddingProvider(),
    )
    with pytest.raises(RetrievalError) as error:
        await service.query("on-prem-devops", QueryRequest(question="Which Java?"))
    assert error.value.code is ErrorCode.VALIDATION_ERROR


@pytest.mark.asyncio
async def test_live_version_is_pinned_even_if_pointer_moves_mid_query(
    seeded: SeededRetrieval,
) -> None:
    new_version_id = u(200)
    seeded.repository.versions[new_version_id] = RetrievalVersion(
        id=new_version_id,
        group_id=seeded.group_id,
        state=CompileState.READY,
        policy_epoch=3,
        knowledge_dna=seeded.repository.versions[seeded.version_id].knowledge_dna,
        health=seeded.repository.versions[seeded.version_id].health,
    )

    def swap_live() -> None:
        group = seeded.repository.groups["on-prem-devops"]
        seeded.repository.replace_group(replace(group, live_version_id=new_version_id))

    llm = HookLlm(swap_live)
    service = RetrievalService(
        seeded.repository,
        llm,
        DeterministicFakeEmbeddingProvider(),
    )
    response = await service.query("on-prem-devops", QueryRequest(question="Which Java?"))

    assert response.version_id == seeded.version_id
    assert seeded.repository.searched_versions[-1] == seeded.version_id


@pytest.mark.asyncio
async def test_policy_epoch_race_discards_generated_answer(seeded: SeededRetrieval) -> None:
    def revoke() -> None:
        group = seeded.repository.groups["on-prem-devops"]
        seeded.repository.replace_group(
            replace(
                group,
                policy_epoch=group.policy_epoch + 1,
                denied_vault_ids=frozenset({seeded.alice_vault}),
            )
        )

    service = RetrievalService(
        seeded.repository,
        HookLlm(revoke),
        DeterministicFakeEmbeddingProvider(),
    )
    with pytest.raises(RetrievalError) as error:
        await service.query("on-prem-devops", QueryRequest(question="Which Java?"))
    assert error.value.code is ErrorCode.POLICY_EPOCH_CHANGED
    assert error.value.status_code == 409


@pytest.mark.asyncio
async def test_deny_overlay_blocks_candidate_snippet_and_llm_payload(
    seeded: SeededRetrieval,
) -> None:
    group = seeded.repository.groups["on-prem-devops"]
    seeded.repository.replace_group(
        replace(
            group,
            policy_epoch=4,
            denied_vault_ids=frozenset({seeded.alice_vault}),
        )
    )
    response = await seeded.service.query("on-prem-devops", QueryRequest(question="Which Java?"))
    assert all(context.vault_id != seeded.alice_vault for context in seeded.llm.last_contexts)
    assert all(citation.evidence_id != seeded.alice_evidence for citation in response.citations)
    assert response.conflicts == []

    with pytest.raises(RetrievalError) as hidden:
        await seeded.service.evidence("on-prem-devops", seeded.alice_evidence)
    assert hidden.value.code is ErrorCode.NOT_FOUND
    explorer = await seeded.service.explorer("on-prem-devops")
    assert {claim.id for claim in explorer.claims} == {seeded.bob_claim, u(32)}


@pytest.mark.asyncio
async def test_one_or_all_mcp_failures_degrade_to_cited_baseline(
    seeded: SeededRetrieval,
) -> None:
    adapters = tuple(
        StaticMcpAdapter(engine, failure=RuntimeError("offline"))
        for engine in ("obsidian-mcp", "arrowhead", "mcpvault", "vaultforge")
    )
    service = RetrievalService(
        seeded.repository,
        seeded.llm,
        DeterministicFakeEmbeddingProvider(),
        mcp_adapters=adapters,
    )
    response = await service.query("on-prem-devops", QueryRequest(question="Which Java?"))
    assert response.answer and response.citations
    assert response.degraded_engines == sorted(adapter.engine for adapter in adapters)


@pytest.mark.asyncio
async def test_mcp_native_score_is_not_added_to_rerank(seeded: SeededRetrieval) -> None:
    adapter = StaticMcpAdapter(
        "mcp",
        candidates=(
            McpCandidate(seeded.bob_chunk, "mcp", 2, 1_000_000, "native", "high", 1),
            McpCandidate(seeded.alice_chunk, "mcp", 1, -1_000_000, "native", "low", 1),
        ),
    )
    service = RetrievalService(
        seeded.repository,
        seeded.llm,
        DeterministicFakeEmbeddingProvider(),
        mcp_adapters=(adapter,),
    )
    await service.query("on-prem-devops", QueryRequest(question="Which Java?"))
    assert seeded.llm.last_contexts
    assert seeded.llm.last_contexts[0].evidence_id == seeded.alice_evidence


@pytest.mark.asyncio
async def test_baseline_failure_returns_no_uncited_answer(seeded: SeededRetrieval) -> None:
    seeded.repository.baseline_failure = True
    with pytest.raises(RetrievalError) as error:
        await seeded.service.query("on-prem-devops", QueryRequest(question="Which Java?"))
    assert error.value.code is ErrorCode.RETRIEVAL_UNAVAILABLE
    assert seeded.llm.last_contexts == ()


@pytest.mark.asyncio
async def test_revoked_or_wrong_group_version_returns_410(seeded: SeededRetrieval) -> None:
    version = seeded.repository.versions[seeded.version_id]
    seeded.repository.versions[seeded.version_id] = replace(version, available=False)
    with pytest.raises(RetrievalError) as error:
        await seeded.service.query(
            "on-prem-devops",
            QueryRequest(question="Which Java?", version_id=seeded.version_id),
        )
    assert error.value.code is ErrorCode.VERSION_GONE
    assert error.value.status_code == 410


@pytest.mark.asyncio
async def test_evidence_snippet_has_exact_provenance_and_500_character_cap(
    seeded: SeededRetrieval,
) -> None:
    snippet = await seeded.service.evidence("on-prem-devops", seeded.alice_evidence)
    assert len(snippet.snippet) == 500
    assert snippet.path == "java/runtime.md"
    assert snippet.heading == "Runtime"
    assert snippet.line_start == 3
    assert snippet.line_end == 4
    assert snippet.revision_id == u(70)
