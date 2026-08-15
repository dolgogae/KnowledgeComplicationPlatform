from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import replace

from app.compiler.domain import CompiledArtifact, CompileInput
from app.compiler.jobs import CompileJobDispatcher
from app.compiler.orchestration import (
    CompileCoordinator,
    GroupCompileState,
    InMemoryCompileRepository,
)
from app.compiler.pipeline import KnowledgeCompiler
from app.db.enums import CompileState

from .conftest import make_grant


class FailingCompiler(KnowledgeCompiler):
    def compile(self, version_id: uuid.UUID, source: CompileInput) -> CompiledArtifact:
        raise RuntimeError("synthetic extraction failure")


class PolicyChangingCompiler(KnowledgeCompiler):
    def __init__(self, hook: Callable[[], None]) -> None:
        super().__init__()
        self.hook = hook

    def compile(self, version_id: uuid.UUID, source: CompileInput) -> CompiledArtifact:
        artifact = super().compile(version_id, source)
        self.hook()
        return artifact


class DegradedCompiler(KnowledgeCompiler):
    def compile(self, version_id: uuid.UUID, source: CompileInput) -> CompiledArtifact:
        return replace(
            super().compile(version_id, source),
            degraded_engines=("arrowhead",),
        )


def test_ready_versions_are_immutable_and_activation_swaps_live_atomically() -> None:
    repository = InMemoryCompileRepository()
    group_id = uuid.UUID(int=700)
    first_grant = make_grant("alice", "Build service requires Java 17.\n")
    repository.put_group(GroupCompileState(group_id, 2, (first_grant,)))
    coordinator = CompileCoordinator(repository, KnowledgeCompiler())

    first_job = coordinator.enqueue(group_id)
    first = coordinator.run(first_job.id)
    assert first.state == CompileState.READY
    assert repository.get_group(group_id).live_version_id == first.id
    first_checksum = first.artifact_checksum

    second_grant = make_grant("alice", "Build service requires Java 21.\n")
    repository.replace_policy(group_id, 2, (second_grant,))
    dispatcher = CompileJobDispatcher(coordinator, worker_id="test-worker")
    second_job = coordinator.enqueue(group_id)
    assert dispatcher.run_once()
    second = repository.get_version(second_job.version_id)

    assert second.state == CompileState.READY
    assert second.id != first.id
    assert repository.get_group(group_id).live_version_id == second.id
    assert repository.get_version(first.id).artifact_checksum == first_checksum
    assert repository.get_version(first.id) == first


def test_failed_compile_leaves_last_ready_version_live() -> None:
    repository = InMemoryCompileRepository()
    group_id = uuid.UUID(int=701)
    repository.put_group(
        GroupCompileState(
            group_id,
            1,
            (make_grant("alice", "Build service requires Java 17.\n"),),
        )
    )
    healthy = CompileCoordinator(repository, KnowledgeCompiler())
    ready = healthy.run(healthy.enqueue(group_id).id)

    repository.replace_policy(
        group_id,
        1,
        (make_grant("alice", "Build service requires Java 21.\n"),),
    )
    failing = CompileCoordinator(repository, FailingCompiler())
    failed = failing.run(failing.enqueue(group_id).id)

    assert failed.state == CompileState.FAILED
    assert failed.failure_code == "RUNTIMEERROR"
    assert repository.get_group(group_id).live_version_id == ready.id


def test_policy_epoch_change_supersedes_build_and_excludes_revoked_source() -> None:
    repository = InMemoryCompileRepository()
    group_id = uuid.UUID(int=702)
    active = make_grant("alice", "Build service requires Java 17.\n")
    repository.put_group(GroupCompileState(group_id, 5, (active,)))

    def revoke() -> None:
        repository.replace_policy(group_id, 6, (replace(active, state="REVOKED"),))

    coordinator = CompileCoordinator(repository, PolicyChangingCompiler(revoke))
    version = coordinator.run(coordinator.enqueue(group_id).id)

    assert version.state == CompileState.SUPERSEDED
    assert repository.get_group(group_id).live_version_id is None
    assert repository.get_group(group_id).policy_epoch == 6
    assert version.artifact is not None
    assert {document.grant_id for document in version.artifact.documents} == {active.grant_id}
    current_source = coordinator._source(repository.get_group(group_id))
    assert current_source.grants == ()


def test_terminal_version_cannot_transition_backwards() -> None:
    repository = InMemoryCompileRepository()
    group_id = uuid.UUID(int=703)
    repository.put_group(
        GroupCompileState(
            group_id,
            1,
            (make_grant("alice", "Build service requires Java 17.\n"),),
        )
    )
    coordinator = CompileCoordinator(repository, KnowledgeCompiler())
    ready = coordinator.run(coordinator.enqueue(group_id).id)

    try:
        repository.transition_version(ready.id, CompileState.BUILDING)
    except ValueError as error:
        assert "invalid compile transition" in str(error)
    else:
        raise AssertionError("terminal Group Brain version was mutated")


def test_valid_baseline_with_failed_adapter_activates_degraded_version() -> None:
    repository = InMemoryCompileRepository()
    group_id = uuid.UUID(int=704)
    repository.put_group(
        GroupCompileState(
            group_id,
            1,
            (make_grant("alice", "Build service requires Java 17.\n"),),
        )
    )
    coordinator = CompileCoordinator(repository, DegradedCompiler())
    version = coordinator.run(coordinator.enqueue(group_id).id)

    assert version.state == CompileState.READY_DEGRADED
    assert version.degraded_engines == ("arrowhead",)
    assert repository.get_group(group_id).live_version_id == version.id
