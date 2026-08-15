from __future__ import annotations

import asyncio
import hashlib
import uuid
from collections.abc import Sequence
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.access.governance_service import GovernanceService
from app.access.records import UserRecord
from app.config import Settings
from app.db.enums import CompileState, GrantState, MembershipState
from app.demo_runtime import DemoRuntime, DemoSeedState
from app.main import create_app
from app.retrieval.domain import GeneratedParagraph, LlmContext
from app.retrieval.errors import RetrievalError
from app.schemas.common import ErrorCode
from app.schemas.knowledge import QueryRequest
from app.vault_sync.domain import ManifestFile
from app.vault_sync.manifest import manifest_sha256
from app.vault_sync.object_store import ContentAddressedObjectStore


def demo_app(tmp_path: Path) -> FastAPI:
    return create_app(
        settings=Settings(
            _env_file=None,
            environment="test",
            demo_mode=True,
            session_cookie_secure=False,
        ),
        object_store=ContentAddressedObjectStore(tmp_path / "objects"),
    )


def login(client: TestClient, username: str) -> None:
    response = client.post("/v1/auth/demo", json={"username": username})
    assert response.status_code == 200, response.text


def approve_bob(client: TestClient, seed: dict[str, object]) -> None:
    membership = client.post(
        f"/v1/groups/on-prem-devops/memberships/{seed['bobMembershipId']}/approve"
    )
    contribution = client.post(
        f"/v1/groups/on-prem-devops/contributions/{seed['bobGrantId']}/approve"
    )
    assert membership.status_code == 200, membership.text
    assert contribution.status_code == 200, contribution.text


def test_demo_seed_is_gated_and_default_vault_sync_uses_shared_runtime(tmp_path: Path) -> None:
    production = create_app(
        settings=Settings(_env_file=None, environment="production", demo_mode=False),
        object_store=ContentAddressedObjectStore(tmp_path / "production-objects"),
    )
    with TestClient(production) as client:
        blocked = client.post("/v1/demo/seed")
    assert blocked.status_code == 403
    assert production.state.access_repository.users == {}
    assert production.state.demo_runtime is None
    assert production.state.vault_sync_service is None

    application = demo_app(tmp_path)
    with TestClient(application) as client:
        login(client, "alice")
        created = client.post("/v1/vaults", json={"alias": "Alice Synced Vault"})
        assert created.status_code == 201, created.text
        vault_id = uuid.UUID(created.json()["id"])
        body = b"# Runtime\nA synced note.\n"
        digest = hashlib.sha256(body).hexdigest()
        files = (ManifestFile("runtime.md", digest, len(body)),)
        opened = client.post(
            f"/v1/vaults/{vault_id}/sync-sessions",
            headers={"Idempotency-Key": "runtime-bridge"},
            json={
                "baseRevisionId": None,
                "manifestSha256": manifest_sha256(files),
                "files": [{"path": "runtime.md", "sha256": digest, "size": len(body)}],
            },
        )
        client.put(
            f"/v1/sync-sessions/{opened.json()['id']}/files/{digest}",
            content=body,
        )
        committed = client.post(f"/v1/sync-sessions/{opened.json()['id']}/commit")

    runtime: DemoRuntime = application.state.demo_runtime
    assert committed.status_code == 200, committed.text
    assert runtime.access.vaults[vault_id].head_revision_id == uuid.UUID(
        committed.json()["revision"]["id"]
    )
    assert (
        runtime.vaults.vaults[vault_id].head_revision_id
        == runtime.access.vaults[vault_id].head_revision_id
    )


def test_pending_bob_is_excluded_then_approval_compiles_conflict(tmp_path: Path) -> None:
    application = demo_app(tmp_path)
    with TestClient(application) as client:
        seed_response = client.post("/v1/demo/seed")
        assert seed_response.status_code == 200, seed_response.text
        seed = seed_response.json()
        before = client.get("/v1/groups/on-prem-devops/explorer")
        login(client, "minji")
        approve_bob(client, seed)
        queued = [
            job
            for job in application.state.access_repository.compile_jobs.values()
            if job.state is CompileState.QUEUED
        ]
        compiled = client.post("/v1/demo/compile", json={})
        after = client.get("/v1/groups/on-prem-devops/explorer")
        compiled_version_id = uuid.UUID(compiled.json()["versionId"])
        runtime: DemoRuntime = application.state.demo_runtime
        alice_evidence = next(
            item
            for item in runtime.retrieval.evidence_records.values()
            if item.version_id == compiled_version_id
            and item.vault_id == uuid.UUID(seed["vaultIds"]["alice"])
        )
        revoked = client.post(
            f"/v1/groups/on-prem-devops/contributions/{seed['aliceGrantId']}/revoke"
        )
        blocked_version = client.get(
            "/v1/groups/on-prem-devops/explorer",
            params={"versionId": str(compiled_version_id)},
        )
        blocked_evidence = client.get(
            f"/v1/groups/on-prem-devops/evidence/{alice_evidence.id}",
            params={"versionId": str(compiled_version_id)},
        )

    bob_membership = runtime.access.memberships[uuid.UUID(seed["bobMembershipId"])]
    bob_grant = runtime.access.grants[uuid.UUID(seed["bobGrantId"])]
    assert {item["object"] for item in before.json()["claims"]} == {"Java 17"}
    assert len(queued) == 1
    assert compiled.json()["state"] == "READY"
    assert bob_membership.state is MembershipState.ACTIVE
    assert bob_grant.state is GrantState.ACTIVE
    assert {item["object"] for item in after.json()["claims"]} == {
        "Java 17",
        "Java 21",
    }
    assert len(runtime.retrieval.conflicts) == 1
    assert revoked.status_code == 200
    assert blocked_version.status_code == 410
    assert blocked_evidence.status_code == 410


class BlockingLlm:
    model_id = "blocking-test"

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def generate(
        self,
        question: str,
        contexts: Sequence[LlmContext],
    ) -> tuple[GeneratedParagraph, ...]:
        del question
        self.started.set()
        await self.release.wait()
        return (GeneratedParagraph("answer", (contexts[0].citation_id,)),)


async def seeded_with_bob(
    runtime: DemoRuntime,
    governance: GovernanceService,
) -> tuple[DemoSeedState, UserRecord]:
    state = await runtime.seed_scenario()
    owner = runtime.access.users[state.user_ids["minji"]]
    await governance.change_membership(
        owner,
        state.group_slug,
        state.bob_membership_id,
        "approve",
    )
    await governance.change_contribution(
        owner,
        state.group_slug,
        state.bob_grant_id,
        "approve",
    )
    compiled = runtime.compile_next()
    assert compiled is not None and compiled.state is CompileState.READY
    return state, owner


@pytest.mark.asyncio
async def test_revoke_discards_inflight_query_and_supersedes_inflight_compile(
    tmp_path: Path,
) -> None:
    application = demo_app(tmp_path)
    runtime: DemoRuntime = application.state.demo_runtime
    governance: GovernanceService = application.state.governance_service
    state, owner = await seeded_with_bob(runtime, governance)
    group = runtime.access.groups[state.group_id]
    old_version_id = group.live_version_id
    assert old_version_id is not None
    alice_evidence = next(
        item
        for item in runtime.retrieval.evidence_records.values()
        if item.version_id == old_version_id and item.vault_id == state.vault_ids["alice"]
    )
    candidate_ids = tuple(
        candidate.chunk_id
        for (version_id, _), candidate in runtime.retrieval.candidates.items()
        if version_id == old_version_id
    )
    runtime.retrieval.set_rankings(
        old_version_id,
        "cached",
        fts=candidate_ids,
        semantic=candidate_ids,
    )

    runtime._queue_group(group.id)
    building = runtime.start_compile()
    assert building is not None
    blocker = BlockingLlm()
    runtime_service = application.state.retrieval_service
    runtime_service.llm_provider = blocker
    query = asyncio.create_task(
        runtime_service.query(group.slug, QueryRequest(question="Which Java?"))
    )
    await blocker.started.wait()

    await governance.change_contribution(
        owner,
        group.slug,
        state.alice_grant_id,
        "revoke",
    )
    blocker.release.set()

    with pytest.raises(RetrievalError) as raced:
        await query
    assert raced.value.code is ErrorCode.POLICY_EPOCH_CHANGED
    assert runtime.access.versions[building.version_id].state is CompileState.SUPERSEDED
    assert await runtime.retrieval.version_is_available(old_version_id) is False
    assert (old_version_id, "cached") not in runtime.retrieval.fts_order
    assert (old_version_id, "cached") not in runtime.retrieval.semantic_order
    with pytest.raises(RetrievalError) as gone:
        await runtime_service.evidence(
            group.slug,
            alice_evidence.id,
            version_id=old_version_id,
        )
    assert gone.value.code is ErrorCode.VERSION_GONE
    assert gone.value.status_code == 410
    assert (
        len(
            [
                job
                for job in runtime.access.compile_jobs.values()
                if job.state is CompileState.QUEUED
            ]
        )
        == 1
    )


@pytest.mark.asyncio
async def test_failed_rebuild_keeps_live_pointer_then_bob_only_rebuild_activates(
    tmp_path: Path,
) -> None:
    application = demo_app(tmp_path)
    runtime: DemoRuntime = application.state.demo_runtime
    governance: GovernanceService = application.state.governance_service
    state, owner = await seeded_with_bob(runtime, governance)
    group = runtime.access.groups[state.group_id]
    old_live = group.live_version_id
    assert old_live is not None

    await governance.change_contribution(
        owner,
        group.slug,
        state.alice_grant_id,
        "revoke",
    )
    assert group.live_version_id == old_live
    assert (
        len(
            [
                job
                for job in runtime.access.compile_jobs.values()
                if job.state is CompileState.QUEUED
            ]
        )
        == 1
    )
    failed = runtime.compile_next(fail=True)
    assert failed is not None and failed.state is CompileState.FAILED
    assert group.live_version_id == old_live

    runtime._queue_group(group.id)
    ready = runtime.compile_next()
    assert ready is not None and ready.state is CompileState.READY
    assert group.live_version_id == ready.id != old_live
    explorer = await application.state.retrieval_service.explorer(group.slug)
    assert {claim.object for claim in explorer.claims} == {"Java 21"}
    assert all(
        evidence.vault_id == state.vault_ids["bob"]
        for evidence in runtime.retrieval.evidence_records.values()
        if evidence.version_id == ready.id
    )
