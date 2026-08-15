from __future__ import annotations

import threading
import uuid
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Protocol

from app.compiler.domain import CompiledArtifact, CompileInput, GrantSnapshot
from app.compiler.pipeline import KnowledgeCompiler
from app.compiler.validation import validate_artifact
from app.db.enums import CompileState

TERMINAL_STATES = frozenset(
    {
        CompileState.READY,
        CompileState.READY_DEGRADED,
        CompileState.FAILED,
        CompileState.SUPERSEDED,
    }
)
ALLOWED_TRANSITIONS = {
    CompileState.QUEUED: frozenset({CompileState.BUILDING}),
    CompileState.BUILDING: frozenset({CompileState.VALIDATING, CompileState.FAILED}),
    CompileState.VALIDATING: frozenset(
        {
            CompileState.READY,
            CompileState.READY_DEGRADED,
            CompileState.FAILED,
            CompileState.SUPERSEDED,
        }
    ),
}


@dataclass(frozen=True, slots=True)
class GroupCompileState:
    group_id: uuid.UUID
    policy_epoch: int
    grants: tuple[GrantSnapshot, ...]
    live_version_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class CompileVersionRecord:
    id: uuid.UUID
    group_id: uuid.UUID
    sequence: int
    state: CompileState
    source: CompileInput
    input_checksum: str
    artifact: CompiledArtifact | None = None
    artifact_checksum: str | None = None
    degraded_engines: tuple[str, ...] = ()
    failure_code: str | None = None
    failure_detail: str | None = None
    ready_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class CompileJobRecord:
    id: uuid.UUID
    group_id: uuid.UUID
    version_id: uuid.UUID
    state: CompileState
    attempt: int = 0
    locked_by: str | None = None
    completed_at: datetime | None = None


class AdvisoryLockProvider(Protocol):
    def advisory_lock(self, group_id: uuid.UUID) -> AbstractContextManager[None]: ...


class CompileRepository(AdvisoryLockProvider, Protocol):
    def get_group(self, group_id: uuid.UUID) -> GroupCompileState: ...

    def find_version_by_input(
        self, group_id: uuid.UUID, input_checksum: str
    ) -> CompileVersionRecord | None: ...

    def create_version(self, source: CompileInput) -> CompileVersionRecord: ...

    def create_job(self, version: CompileVersionRecord) -> CompileJobRecord: ...

    def get_version(self, version_id: uuid.UUID) -> CompileVersionRecord: ...

    def get_job(self, job_id: uuid.UUID) -> CompileJobRecord: ...

    def claim_next(self, worker_id: str) -> CompileJobRecord | None: ...

    def transition_version(
        self,
        version_id: uuid.UUID,
        state: CompileState,
        *,
        artifact: CompiledArtifact | None = None,
        failure_code: str | None = None,
        failure_detail: str | None = None,
    ) -> CompileVersionRecord: ...

    def transition_job(self, job_id: uuid.UUID, state: CompileState) -> CompileJobRecord: ...

    def activate(self, version_id: uuid.UUID) -> CompileVersionRecord: ...


class InMemoryCompileRepository:
    """Transactional test repository with per-Group advisory lock semantics."""

    def __init__(self) -> None:
        self._groups: dict[uuid.UUID, GroupCompileState] = {}
        self._versions: dict[uuid.UUID, CompileVersionRecord] = {}
        self._jobs: dict[uuid.UUID, CompileJobRecord] = {}
        self._locks: dict[uuid.UUID, threading.RLock] = {}
        self._mutex = threading.RLock()

    def put_group(self, group: GroupCompileState) -> None:
        with self._mutex:
            self._groups[group.group_id] = group
            self._locks.setdefault(group.group_id, threading.RLock())

    def replace_policy(
        self, group_id: uuid.UUID, policy_epoch: int, grants: tuple[GrantSnapshot, ...]
    ) -> None:
        with self.advisory_lock(group_id):
            group = self.get_group(group_id)
            if policy_epoch < group.policy_epoch:
                raise ValueError("policy_epoch cannot decrease")
            self._groups[group_id] = replace(group, policy_epoch=policy_epoch, grants=tuple(grants))

    @contextmanager
    def advisory_lock(self, group_id: uuid.UUID) -> Iterator[None]:
        with self._mutex:
            lock = self._locks.setdefault(group_id, threading.RLock())
        with lock:
            yield

    def get_group(self, group_id: uuid.UUID) -> GroupCompileState:
        try:
            return self._groups[group_id]
        except KeyError as error:
            raise KeyError(f"unknown group {group_id}") from error

    def find_version_by_input(
        self, group_id: uuid.UUID, input_checksum: str
    ) -> CompileVersionRecord | None:
        return next(
            (
                version
                for version in self._versions.values()
                if version.group_id == group_id and version.input_checksum == input_checksum
            ),
            None,
        )

    def create_version(self, source: CompileInput) -> CompileVersionRecord:
        with self._mutex:
            sequence = 1 + max(
                (
                    version.sequence
                    for version in self._versions.values()
                    if version.group_id == source.group_id
                ),
                default=0,
            )
            record = CompileVersionRecord(
                id=uuid.uuid4(),
                group_id=source.group_id,
                sequence=sequence,
                state=CompileState.QUEUED,
                source=source,
                input_checksum=source.input_checksum,
            )
            self._versions[record.id] = record
            return record

    def create_job(self, version: CompileVersionRecord) -> CompileJobRecord:
        with self._mutex:
            job = CompileJobRecord(uuid.uuid4(), version.group_id, version.id, CompileState.QUEUED)
            self._jobs[job.id] = job
            return job

    def get_version(self, version_id: uuid.UUID) -> CompileVersionRecord:
        return self._versions[version_id]

    def get_job(self, job_id: uuid.UUID) -> CompileJobRecord:
        return self._jobs[job_id]

    def claim_next(self, worker_id: str) -> CompileJobRecord | None:
        with self._mutex:
            pending = sorted(
                (job for job in self._jobs.values() if job.state == CompileState.QUEUED),
                key=lambda job: str(job.id),
            )
            if not pending:
                return None
            job = replace(
                pending[0],
                state=CompileState.BUILDING,
                attempt=pending[0].attempt + 1,
                locked_by=worker_id,
            )
            self._jobs[job.id] = job
            return job

    def transition_version(
        self,
        version_id: uuid.UUID,
        state: CompileState,
        *,
        artifact: CompiledArtifact | None = None,
        failure_code: str | None = None,
        failure_detail: str | None = None,
    ) -> CompileVersionRecord:
        with self._mutex:
            current = self._versions[version_id]
            if current.state in TERMINAL_STATES or state not in ALLOWED_TRANSITIONS[current.state]:
                raise ValueError(f"invalid compile transition {current.state} -> {state}")
            updated = replace(
                current,
                state=state,
                artifact=artifact if artifact is not None else current.artifact,
                artifact_checksum=(
                    artifact.artifact_checksum
                    if artifact is not None
                    else current.artifact_checksum
                ),
                degraded_engines=(
                    artifact.degraded_engines if artifact is not None else current.degraded_engines
                ),
                failure_code=failure_code,
                failure_detail=failure_detail,
                ready_at=datetime.now(UTC)
                if state in {CompileState.READY, CompileState.READY_DEGRADED}
                else None,
            )
            self._versions[version_id] = updated
            return updated

    def transition_job(self, job_id: uuid.UUID, state: CompileState) -> CompileJobRecord:
        with self._mutex:
            current = self._jobs[job_id]
            if current.state in TERMINAL_STATES:
                raise ValueError("terminal compile jobs are immutable")
            updated = replace(
                current,
                state=state,
                completed_at=datetime.now(UTC) if state in TERMINAL_STATES else None,
            )
            self._jobs[job_id] = updated
            return updated

    def activate(self, version_id: uuid.UUID) -> CompileVersionRecord:
        with self._mutex:
            current = self._versions[version_id]
            if current.state != CompileState.VALIDATING or current.artifact is None:
                raise ValueError("only a validated artifact can be activated")
            ready_state = (
                CompileState.READY_DEGRADED
                if current.artifact.degraded_engines
                else CompileState.READY
            )
            updated = self.transition_version(version_id, ready_state)
            group = self._groups[current.group_id]
            self._groups[current.group_id] = replace(group, live_version_id=version_id)
            return updated


class CompileCoordinator:
    def __init__(self, repository: CompileRepository, compiler: KnowledgeCompiler) -> None:
        self.repository = repository
        self.compiler = compiler

    def _source(
        self, group: GroupCompileState, compiled_at: datetime | None = None
    ) -> CompileInput:
        return CompileInput(
            group_id=group.group_id,
            policy_epoch=group.policy_epoch,
            compiled_at=compiled_at or datetime.now(UTC),
            grants=group.grants,
            model_ids=self.compiler.model_ids,
            prompt_version=self.compiler.extraction_provider.prompt_version,
        )

    def enqueue(self, group_id: uuid.UUID) -> CompileJobRecord:
        with self.repository.advisory_lock(group_id):
            source = self._source(self.repository.get_group(group_id))
            existing = self.repository.find_version_by_input(group_id, source.input_checksum)
            if existing is not None:
                raise ValueError("this frozen input already has a Group Brain version")
            version = self.repository.create_version(source)
            return self.repository.create_job(version)

    def run_next(self, worker_id: str) -> CompileJobRecord | None:
        job = self.repository.claim_next(worker_id)
        if job is None:
            return None
        self.run(job.id)
        return self.repository.get_job(job.id)

    def run(self, job_id: uuid.UUID) -> CompileVersionRecord:
        job = self.repository.get_job(job_id)
        version = self.repository.get_version(job.version_id)
        if job.state == CompileState.QUEUED:
            self.repository.transition_job(job.id, CompileState.BUILDING)
        if version.state != CompileState.QUEUED:
            raise ValueError("compile version is not queued")
        self.repository.transition_version(version.id, CompileState.BUILDING)
        try:
            artifact = self.compiler.compile(version.id, version.source)
            self.repository.transition_version(
                version.id, CompileState.VALIDATING, artifact=artifact
            )
            self.repository.transition_job(job.id, CompileState.VALIDATING)
            validate_artifact(artifact, version.source)
            with self.repository.advisory_lock(version.group_id):
                current_group = self.repository.get_group(version.group_id)
                current_source = self._source(current_group, version.source.compiled_at)
                if current_source.input_checksum != version.input_checksum:
                    superseded = self.repository.transition_version(
                        version.id, CompileState.SUPERSEDED
                    )
                    self.repository.transition_job(job.id, CompileState.SUPERSEDED)
                    return superseded
                activated = self.repository.activate(version.id)
                self.repository.transition_job(job.id, activated.state)
                return activated
        except Exception as error:
            current = self.repository.get_version(version.id)
            if current.state not in TERMINAL_STATES:
                self.repository.transition_version(
                    version.id,
                    CompileState.FAILED,
                    failure_code=type(error).__name__.upper(),
                    failure_detail=str(error),
                )
            current_job = self.repository.get_job(job.id)
            if current_job.state not in TERMINAL_STATES:
                self.repository.transition_job(job.id, CompileState.FAILED)
            return self.repository.get_version(version.id)
