from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sys
import uuid
from pathlib import Path

import pytest

from app.db.enums import EngineArtifactState
from app.mcp.adapter import StdioMcpAdapter
from app.mcp.errors import (
    CircuitOpenError,
    ImmutableArtifactError,
    LockValidationError,
    ProviderCrashedError,
    ProviderProtocolError,
    ProviderTimeoutError,
    WorkspaceSecurityError,
)
from app.mcp.kernel import McpProviderKernel
from app.mcp.lockfile import McpLock, repository_lock_path
from app.mcp.records import InMemoryEngineArtifactRepository
from app.mcp.types import ArtifactReference, ProviderProcessConfig
from app.mcp.workspace import IsolatedWorkspaceManager

FAKE_SERVER = Path(__file__).parent / "fixtures" / "fake_mcp_server.py"


def make_lock(tmp_path: Path, engines: tuple[str, ...]) -> McpLock:
    digest = hashlib.sha256(FAKE_SERVER.read_bytes()).hexdigest()
    value = {
        "lockVersion": 1,
        "providers": [
            {
                "id": engine,
                "version": "1.2.3",
                "commit": "a" * 40,
                "verified": True,
                "transport": "stdio",
                "artifact": {"sha256": digest},
            }
            for engine in engines
        ],
    }
    lock_path = tmp_path / "mcp-lock.json"
    lock_path.write_text(json.dumps(value), encoding="utf-8")
    return McpLock.load(lock_path)


def make_adapter(
    tmp_path: Path,
    engine: str,
    *,
    mode: str = "normal",
    score: float = 10.0,
    query_timeout: float = 1.0,
    max_results: int = 40,
    max_stderr: int = 65_536,
    lock: McpLock | None = None,
    workspaces: IsolatedWorkspaceManager | None = None,
    failure_threshold: int = 3,
) -> tuple[StdioMcpAdapter, IsolatedWorkspaceManager]:
    selected_lock = lock or make_lock(tmp_path, (engine,))
    selected_workspaces = workspaces or IsolatedWorkspaceManager(tmp_path / "artifacts")
    config = ProviderProcessConfig(
        engine=engine,
        version="1.2.3",
        argv=(
            sys.executable,
            str(FAKE_SERVER),
            "--mode",
            mode,
            "--score",
            str(score),
        ),
        artifact_path=FAKE_SERVER,
        query_timeout_seconds=query_timeout,
        max_results=max_results,
        max_stderr_bytes=max_stderr,
    )
    return (
        StdioMcpAdapter(
            config,
            selected_lock,
            selected_workspaces,
            failure_threshold=failure_threshold,
        ),
        selected_workspaces,
    )


def make_vault(tmp_path: Path) -> Path:
    vault = tmp_path / "frozen-vault"
    vault.mkdir()
    (vault / "note.md").write_text("# Java\nUse a pinned runtime.\n", encoding="utf-8")
    return vault


async def build_adapter(
    adapter: StdioMcpAdapter,
    workspaces: IsolatedWorkspaceManager,
    vault: Path,
    group_version_id: uuid.UUID,
) -> ArtifactReference:
    workspace = workspaces.prepare(group_version_id, adapter.engine, vault)
    return await adapter.build(group_version_id, workspace)


def process_exists(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_repository_lock_refuses_unverified_foundation_entries(tmp_path: Path) -> None:
    config = ProviderProcessConfig(
        engine="obsidian-mcp",
        version="2.3.2",
        argv=(sys.executable, str(FAKE_SERVER)),
        artifact_path=FAKE_SERVER,
    )
    lock = McpLock.load(repository_lock_path())

    with pytest.raises(LockValidationError, match="not verified"):
        lock.validate(config)


def test_lock_rejects_runtime_npx_and_checksum_mismatch(tmp_path: Path) -> None:
    lock = make_lock(tmp_path, ("fake-engine",))
    npx = ProviderProcessConfig(
        engine="fake-engine",
        version="1.2.3",
        argv=("/usr/local/bin/npx", "-y", "package@latest"),
        artifact_path=FAKE_SERVER,
    )
    with pytest.raises(LockValidationError, match="forbidden"):
        lock.validate(npx)

    altered = tmp_path / "altered.py"
    altered.write_text("print('not pinned')", encoding="utf-8")
    mismatch = ProviderProcessConfig(
        engine="fake-engine",
        version="1.2.3",
        argv=(sys.executable, str(altered)),
        artifact_path=altered,
    )
    with pytest.raises(LockValidationError, match="checksum mismatch"):
        lock.validate(mismatch)


def test_lock_accepts_matching_npm_integrity(tmp_path: Path) -> None:
    integrity = "sha512-YWJjZA=="
    value = {
        "lockVersion": 1,
        "providers": [
            {
                "id": "npm-engine",
                "version": "1.2.3",
                "commit": "b" * 40,
                "verified": True,
                "transport": "stdio",
                "artifact": {"npmIntegrity": integrity},
            }
        ],
    }
    path = tmp_path / "npm-lock.json"
    path.write_text(json.dumps(value), encoding="utf-8")
    config = ProviderProcessConfig(
        engine="npm-engine",
        version="1.2.3",
        argv=(sys.executable, str(FAKE_SERVER)),
        artifact_path=FAKE_SERVER,
        artifact_integrity=integrity,
    )
    McpLock.load(path).validate(config)


def test_workspace_rejects_symlink_source_and_escape(tmp_path: Path) -> None:
    manager = IsolatedWorkspaceManager(tmp_path / "artifacts")
    vault = make_vault(tmp_path)
    (vault / "escape.md").symlink_to("/etc/passwd")

    with pytest.raises(WorkspaceSecurityError, match="without symlinks"):
        manager.prepare(uuid.uuid4(), "fake-engine", vault)

    (vault / "escape.md").unlink()
    workspace = manager.prepare(uuid.uuid4(), "fake-engine", vault)
    with pytest.raises(WorkspaceSecurityError, match="escapes"):
        manager.validate_artifact(workspace, Path("/etc/passwd"))


@pytest.mark.asyncio
async def test_partial_framing_build_search_cap_and_explicit_destroy(tmp_path: Path) -> None:
    adapter, workspaces = make_adapter(tmp_path, "partial-engine", mode="partial", max_results=3)
    group_version_id = uuid.uuid4()
    try:
        capabilities = await adapter.capabilities()
        assert capabilities.operations == ("build", "search", "health", "destroy")
        artifact = await build_adapter(adapter, workspaces, make_vault(tmp_path), group_version_id)
        results = await adapter.search(artifact, "java runtime")

        assert len(results) == 2
        assert [result.rank for result in results] == [1, 2]
        assert all(result.engine == "partial-engine" for result in results)
        provider_root = artifact.location.parent
        assert provider_root.exists()

        await adapter.destroy(artifact)
        assert not provider_root.exists()
    finally:
        await adapter.close()


@pytest.mark.asyncio
async def test_result_cap_ignores_untrusted_provider_ranks(tmp_path: Path) -> None:
    adapter, workspaces = make_adapter(tmp_path, "cap-engine", mode="too-many", max_results=7)
    try:
        artifact = await build_adapter(adapter, workspaces, make_vault(tmp_path), uuid.uuid4())
        results = await adapter.search(artifact, "runtime")
        assert len(results) == 7
        assert [result.rank for result in results] == list(range(1, 8))
    finally:
        await adapter.close()


@pytest.mark.asyncio
async def test_search_rejects_mutated_immutable_artifact(tmp_path: Path) -> None:
    adapter, workspaces = make_adapter(tmp_path, "mutation-engine")
    try:
        artifact = await build_adapter(adapter, workspaces, make_vault(tmp_path), uuid.uuid4())
        (artifact.location / "index.json").write_text("tampered", encoding="utf-8")
        with pytest.raises(ProviderProtocolError, match="checksum changed"):
            await adapter.search(artifact, "runtime")
    finally:
        await adapter.close()


@pytest.mark.asyncio
async def test_query_timeout_terminates_provider_process_group(tmp_path: Path) -> None:
    adapter, workspaces = make_adapter(tmp_path, "hang-engine", mode="hang", query_timeout=0.03)
    artifact = await build_adapter(adapter, workspaces, make_vault(tmp_path), uuid.uuid4())
    pid = int(artifact.metadata["pid"])
    assert process_exists(pid)
    try:
        with pytest.raises(ProviderTimeoutError, match="timed out"):
            await adapter.search(artifact, "never finishes")
        assert not process_exists(pid)
    finally:
        await adapter.close()


@pytest.mark.asyncio
async def test_cancellation_terminates_provider_process_group(tmp_path: Path) -> None:
    adapter, workspaces = make_adapter(tmp_path, "cancel-engine", mode="hang")
    artifact = await build_adapter(adapter, workspaces, make_vault(tmp_path), uuid.uuid4())
    pid = int(artifact.metadata["pid"])
    task = asyncio.create_task(adapter.search(artifact, "cancel me"))
    await asyncio.sleep(0.03)
    task.cancel()
    try:
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not process_exists(pid)
    finally:
        await adapter.close()


@pytest.mark.asyncio
async def test_crash_stderr_is_bounded_and_opens_circuit(tmp_path: Path) -> None:
    adapter, workspaces = make_adapter(
        tmp_path,
        "crash-engine",
        mode="crash",
        max_stderr=128,
        failure_threshold=1,
    )
    try:
        artifact = await build_adapter(adapter, workspaces, make_vault(tmp_path), uuid.uuid4())
        with pytest.raises(ProviderCrashedError, match="exited 17") as caught:
            await adapter.search(artifact, "crash")
        assert len(str(caught.value)) < 400
        health = await adapter.health()
        assert not health.healthy
        assert health.circuit_open
        with pytest.raises(CircuitOpenError):
            await adapter.search(artifact, "still open")
    finally:
        await adapter.close()


@pytest.mark.asyncio
async def test_kernel_records_partial_build_degradation_and_cleans_failure(
    tmp_path: Path,
) -> None:
    lock = make_lock(tmp_path, ("healthy-engine", "malicious-engine"))
    workspaces = IsolatedWorkspaceManager(tmp_path / "artifacts")
    healthy, _ = make_adapter(tmp_path, "healthy-engine", lock=lock, workspaces=workspaces)
    malicious, _ = make_adapter(
        tmp_path,
        "malicious-engine",
        mode="malicious-path",
        lock=lock,
        workspaces=workspaces,
    )
    repository = InMemoryEngineArtifactRepository()
    kernel = McpProviderKernel((healthy, malicious), workspaces, repository)
    group_version_id = uuid.uuid4()
    try:
        summary = await kernel.build_all(group_version_id, make_vault(tmp_path))
        assert summary.baseline_available
        assert summary.degraded_engines == ("malicious-engine",)
        assert repository.records[(group_version_id, "healthy-engine")].state is (
            EngineArtifactState.READY
        )
        assert repository.records[(group_version_id, "malicious-engine")].state is (
            EngineArtifactState.FAILED
        )
        assert not workspaces.workspace_for(group_version_id, "malicious-engine").exists()
    finally:
        await kernel.close()


@pytest.mark.asyncio
async def test_all_provider_build_failures_preserve_postgres_baseline(tmp_path: Path) -> None:
    lock = make_lock(tmp_path, ("failure-one", "failure-two"))
    workspaces = IsolatedWorkspaceManager(tmp_path / "artifacts")
    providers = tuple(
        make_adapter(
            tmp_path,
            engine,
            mode="build-error",
            lock=lock,
            workspaces=workspaces,
        )[0]
        for engine in ("failure-one", "failure-two")
    )
    kernel = McpProviderKernel(providers, workspaces, InMemoryEngineArtifactRepository())
    try:
        summary = await kernel.build_all(uuid.uuid4(), make_vault(tmp_path))
        assert summary.degraded_engines == ("failure-one", "failure-two")
        assert summary.baseline_available is True
        assert all(outcome.artifact is None for outcome in summary.outcomes)
    finally:
        await kernel.close()


@pytest.mark.asyncio
async def test_search_keeps_native_scores_in_separate_ranked_lists(tmp_path: Path) -> None:
    lock = make_lock(tmp_path, ("large-score", "small-score"))
    workspaces = IsolatedWorkspaceManager(tmp_path / "artifacts")
    large, _ = make_adapter(
        tmp_path, "large-score", score=1_000_000, lock=lock, workspaces=workspaces
    )
    small, _ = make_adapter(tmp_path, "small-score", score=0.001, lock=lock, workspaces=workspaces)
    kernel = McpProviderKernel((large, small), workspaces, InMemoryEngineArtifactRepository())
    try:
        built = await kernel.build_all(uuid.uuid4(), make_vault(tmp_path))
        artifacts = {
            outcome.engine: outcome.artifact
            for outcome in built.outcomes
            if outcome.artifact is not None
        }
        searched = await kernel.search_all(artifacts, "runtime")
        ranked = searched.ranked_lists()
        assert ranked["large-score"][0].native_score == 1_000_000
        assert ranked["small-score"][0].native_score == 0.001
        assert ranked["large-score"][0].rank == ranked["small-score"][0].rank == 1
        assert not hasattr(searched, "combined_score")
        assert searched.baseline_available
    finally:
        await kernel.close()


@pytest.mark.asyncio
async def test_ready_artifact_cannot_be_overwritten_and_destroy_is_explicit(
    tmp_path: Path,
) -> None:
    adapter, workspaces = make_adapter(tmp_path, "immutable-engine")
    repository = InMemoryEngineArtifactRepository()
    kernel = McpProviderKernel((adapter,), workspaces, repository)
    group_version_id = uuid.uuid4()
    try:
        first = await kernel.build_all(group_version_id, make_vault(tmp_path))
        artifact = first.outcomes[0].artifact
        assert artifact is not None

        with pytest.raises(ImmutableArtifactError, match="already exists"):
            await kernel.build_all(group_version_id, tmp_path / "frozen-vault")
        assert artifact.location.exists()

        await kernel.destroy(artifact)
        assert repository.records[(group_version_id, "immutable-engine")].state is (
            EngineArtifactState.DESTROYED
        )
        assert not artifact.location.exists()
    finally:
        await kernel.close()
