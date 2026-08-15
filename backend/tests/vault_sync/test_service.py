from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.schemas.common import ErrorCode
from app.schemas.vault import FileManifestEntry, SyncSessionCreate, VaultCreate
from app.vault_sync.domain import ManifestFile
from app.vault_sync.errors import VaultSyncError
from app.vault_sync.manifest import manifest_sha256
from app.vault_sync.object_store import ContentAddressedObjectStore
from app.vault_sync.repository import InMemoryVaultRepository
from app.vault_sync.service import VaultSyncService


@dataclass
class ManualClock:
    value: datetime = datetime(2026, 8, 15, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.value

    def advance(self, **kwargs: float) -> None:
        self.value += timedelta(**kwargs)


class IdFactory:
    def __init__(self) -> None:
        self.value = 100

    def __call__(self) -> uuid.UUID:
        self.value += 1
        return uuid.UUID(int=self.value)


@dataclass
class Harness:
    owner_id: uuid.UUID
    repo: InMemoryVaultRepository
    store: ContentAddressedObjectStore
    service: VaultSyncService
    clock: ManualClock


@pytest.fixture
def harness(tmp_path: Path) -> Harness:
    clock = ManualClock()
    repository = InMemoryVaultRepository()
    store = ContentAddressedObjectStore(tmp_path / "objects")
    service = VaultSyncService(repository, store, clock=clock, uuid_factory=IdFactory())
    return Harness(uuid.UUID(int=1), repository, store, service, clock)


def digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def command(entries: list[tuple[str, bytes]], base: uuid.UUID | None = None) -> SyncSessionCreate:
    files = tuple(
        ManifestFile(path, digest(content), len(content))
        for path, content in sorted(entries, key=lambda item: item[0].encode())
    )
    return SyncSessionCreate(
        base_revision_id=base,
        manifest_sha256=manifest_sha256(files),
        files=[
            FileManifestEntry(path=file.path, sha256=file.sha256, size=file.size)
            for file in files
        ],
    )


async def create_vault(harness: Harness) -> uuid.UUID:
    vault = await harness.service.create_vault(harness.owner_id, VaultCreate(alias="My Vault"))
    return vault.id


@pytest.mark.asyncio
async def test_partial_upload_and_bad_content_never_change_head(harness: Harness) -> None:
    vault_id = await create_vault(harness)
    first = b"first note"
    second = "둘째 노트".encode()
    session, replayed = await harness.service.create_sync_session(
        harness.owner_id,
        vault_id,
        command([("a.md", first), ("한글/b.md", second)]),
        "initial",
    )
    assert replayed is False
    assert session.required_hashes == sorted([digest(first), digest(second)])

    await harness.service.upload_file(harness.owner_id, session.id, digest(first), first)
    with pytest.raises(VaultSyncError) as missing:
        await harness.service.commit_sync_session(harness.owner_id, session.id)
    assert missing.value.code is ErrorCode.MISSING_UPLOADS
    assert (await harness.service.get_head(harness.owner_id, vault_id)).revision is None
    assert harness.repo.revisions == {}

    with pytest.raises(VaultSyncError) as invalid:
        await harness.service.upload_file(
            harness.owner_id,
            session.id,
            digest(second),
            b"not the expected bytes",
        )
    assert invalid.value.code is ErrorCode.BAD_REQUEST
    assert not harness.store.has(digest(second))
    assert (await harness.service.get_head(harness.owner_id, vault_id)).revision is None


@pytest.mark.asyncio
async def test_commit_is_atomic_immutable_and_idempotent(harness: Harness) -> None:
    vault_id = await create_vault(harness)
    body = b"immutable markdown"
    request = command([("note.md", body)])
    session, _ = await harness.service.create_sync_session(
        harness.owner_id, vault_id, request, "same-key"
    )
    await harness.service.upload_file(harness.owner_id, session.id, digest(body), body)
    first = await harness.service.commit_sync_session(harness.owner_id, session.id)
    replay = await harness.service.commit_sync_session(harness.owner_id, session.id)
    replayed_session, was_replayed = await harness.service.create_sync_session(
        harness.owner_id, vault_id, request, "same-key"
    )

    assert first.created is True
    assert replay.created is True
    assert replay.revision.id == first.revision.id
    assert replayed_session.id == session.id
    assert was_replayed is True
    assert len(harness.repo.revisions) == 1
    assert len(tuple((harness.store.root).rglob(digest(body)))) == 1
    head = await harness.service.get_head(harness.owner_id, vault_id)
    assert head.revision == first.revision


@pytest.mark.asyncio
async def test_idempotency_conflict_precedes_stale_base_and_stale_commit_is_safe(
    harness: Harness,
) -> None:
    vault_id = await create_vault(harness)
    one = b"one"
    two = b"two"
    pending, _ = await harness.service.create_sync_session(
        harness.owner_id, vault_id, command([("note.md", one)]), "reused"
    )
    with pytest.raises(VaultSyncError) as conflict:
        await harness.service.create_sync_session(
            harness.owner_id,
            vault_id,
            command([("note.md", two)], uuid.UUID(int=999)),
            "reused",
        )
    assert conflict.value.code is ErrorCode.IDEMPOTENCY_CONFLICT

    winner, _ = await harness.service.create_sync_session(
        harness.owner_id, vault_id, command([("winner.md", two)]), "winner"
    )
    await harness.service.upload_file(harness.owner_id, winner.id, digest(two), two)
    won = await harness.service.commit_sync_session(harness.owner_id, winner.id)
    await harness.service.upload_file(harness.owner_id, pending.id, digest(one), one)
    with pytest.raises(VaultSyncError) as stale:
        await harness.service.commit_sync_session(harness.owner_id, pending.id)
    assert stale.value.code is ErrorCode.REBASE_REQUIRED
    assert (await harness.service.get_head(harness.owner_id, vault_id)).revision == won.revision
    assert len(harness.repo.revisions) == 1


@pytest.mark.asyncio
async def test_one_file_change_uploads_and_revises_only_changed_content(harness: Harness) -> None:
    vault_id = await create_vault(harness)
    unchanged = b"same"
    old = b"ten percent"
    initial, _ = await harness.service.create_sync_session(
        harness.owner_id,
        vault_id,
        command([("a.md", unchanged), ("b.md", old)]),
        "initial",
    )
    for body in (unchanged, old):
        await harness.service.upload_file(harness.owner_id, initial.id, digest(body), body)
    first = await harness.service.commit_sync_session(harness.owner_id, initial.id)

    changed = b"twenty percent"
    incremental, _ = await harness.service.create_sync_session(
        harness.owner_id,
        vault_id,
        command([("a.md", unchanged), ("b.md", changed)], first.revision.id),
        "incremental",
    )
    assert incremental.required_hashes == [digest(changed)]
    assert [(delta.kind, delta.path) for delta in incremental.delta] == [("modify", "b.md")]
    with pytest.raises(VaultSyncError) as unnecessary:
        await harness.service.upload_file(
            harness.owner_id, incremental.id, digest(unchanged), unchanged
        )
    assert unnecessary.value.code is ErrorCode.STATE_CONFLICT
    await harness.service.upload_file(harness.owner_id, incremental.id, digest(changed), changed)
    second = await harness.service.commit_sync_session(harness.owner_id, incremental.id)
    assert second.revision.parent_revision_id == first.revision.id
    assert len(harness.repo.revisions) == 2


@pytest.mark.asyncio
async def test_identical_head_creates_no_revision_blob_or_compile(harness: Harness) -> None:
    vault_id = await create_vault(harness)
    group_id = uuid.UUID(int=55)
    harness.repo.activate_grant(vault_id, group_id)
    body = b"same manifest"
    request = command([("note.md", body)])
    initial, _ = await harness.service.create_sync_session(
        harness.owner_id, vault_id, request, "initial"
    )
    await harness.service.upload_file(harness.owner_id, initial.id, digest(body), body)
    first = await harness.service.commit_sync_session(harness.owner_id, initial.id)
    assert first.compile_queued is True
    harness.repo.queued_compiles.clear()

    unchanged_request = command([("note.md", body)], first.revision.id)
    unchanged, _ = await harness.service.create_sync_session(
        harness.owner_id, vault_id, unchanged_request, "unchanged"
    )
    assert unchanged.required_hashes == []
    assert unchanged.delta == []
    result = await harness.service.commit_sync_session(harness.owner_id, unchanged.id)
    assert result.created is False
    assert result.revision.id == first.revision.id
    assert result.compile_queued is False
    assert len(harness.repo.revisions) == 1
    assert harness.repo.queued_compiles == {}


@pytest.mark.asyncio
async def test_active_grant_compile_is_debounced_to_one_job(harness: Harness) -> None:
    vault_id = await create_vault(harness)
    group_id = uuid.UUID(int=77)
    harness.repo.activate_grant(vault_id, group_id)
    first_body = b"v1"
    initial, _ = await harness.service.create_sync_session(
        harness.owner_id, vault_id, command([("note.md", first_body)]), "v1"
    )
    await harness.service.upload_file(harness.owner_id, initial.id, digest(first_body), first_body)
    first = await harness.service.commit_sync_session(harness.owner_id, initial.id)
    first_job = harness.repo.queued_compiles[group_id]
    assert first_job.available_at == harness.clock.value + timedelta(seconds=30)

    harness.clock.advance(seconds=10)
    second_body = b"v2"
    next_session, _ = await harness.service.create_sync_session(
        harness.owner_id,
        vault_id,
        command([("note.md", second_body)], first.revision.id),
        "v2",
    )
    await harness.service.upload_file(
        harness.owner_id, next_session.id, digest(second_body), second_body
    )
    second = await harness.service.commit_sync_session(harness.owner_id, next_session.id)

    assert second.compile_queued is True
    assert len(harness.repo.queued_compiles) == 1
    job = harness.repo.queued_compiles[group_id]
    assert job.source_revision_id == second.revision.id
    assert job.available_at == harness.clock.value + timedelta(seconds=30)


@pytest.mark.asyncio
@pytest.mark.parametrize("content", [b"bad\x00markdown", b"\xff\xfe"])
async def test_binary_markdown_is_rejected_without_a_blob(harness: Harness, content: bytes) -> None:
    vault_id = await create_vault(harness)
    session, _ = await harness.service.create_sync_session(
        harness.owner_id, vault_id, command([("bad.md", content)]), "binary"
    )
    with pytest.raises(VaultSyncError) as error:
        await harness.service.upload_file(
            harness.owner_id, session.id, digest(content), content
        )
    assert error.value.code is ErrorCode.BAD_REQUEST
    assert not harness.store.has(digest(content))
