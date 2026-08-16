from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.access.sqlalchemy_repository import group_advisory_key
from app.compiler.domain import CompileInput, GrantSnapshot, VaultMarkdownFile
from app.compiler.pipeline import KnowledgeCompiler
from app.compiler.providers import (
    DeterministicFakeEmbeddingProvider,
    DeterministicFakeExtractionProvider,
)
from app.compiler.sqlalchemy_worker import SqlCompileWorker, signed_uuid_advisory_key
from app.config import Settings
from app.vault_sync.object_store import ContentAddressedObjectStore


def test_worker_uses_governance_group_advisory_key() -> None:
    positive = uuid.UUID("01234567-89ab-cdef-0000-000000000001")
    negative = uuid.UUID("fedcba98-7654-3210-0000-000000000001")
    assert signed_uuid_advisory_key(positive) == group_advisory_key(positive)
    assert signed_uuid_advisory_key(negative) == group_advisory_key(negative)
    assert signed_uuid_advisory_key(positive) >= 0
    assert signed_uuid_advisory_key(negative) < 0


def test_materialized_workspace_has_exact_version_chunk_manifest(tmp_path: Path) -> None:
    compiler = KnowledgeCompiler(
        DeterministicFakeEmbeddingProvider(dimensions=1_536),
        DeterministicFakeExtractionProvider(),
    )
    version_id = uuid.UUID(int=20)
    grant = GrantSnapshot(
        grant_id=uuid.UUID(int=21),
        vault_source_id=uuid.UUID(int=22),
        vault_alias="alice",
        state="ACTIVE",
        revision_id=uuid.UUID(int=23),
        revision_at=datetime(2026, 8, 16, tzinfo=UTC),
        files=(
            VaultMarkdownFile(
                uuid.UUID(int=24),
                "runtime.md",
                "# Runtime\n\nBuild service requires Java 17.\n",
            ),
        ),
    )
    source = CompileInput(
        group_id=uuid.UUID(int=25),
        policy_epoch=1,
        compiled_at=datetime(2026, 8, 16, tzinfo=UTC),
        grants=(grant,),
        model_ids=compiler.model_ids,
        prompt_version=compiler.extraction_provider.prompt_version,
    )
    artifact = compiler.compile(version_id, source)
    settings = Settings.model_validate(
        {
            "provider_workspace_path": str(tmp_path / "providers"),
            "object_store_path": str(tmp_path / "objects"),
        }
    )
    worker = SqlCompileWorker(
        cast(async_sessionmaker[AsyncSession], object()),
        ContentAddressedObjectStore(tmp_path / "objects"),
        compiler,
        settings,
    )

    frozen = worker._materialize_frozen_vault(version_id, source, artifact)
    manifest = json.loads((frozen / ".group-brain/chunk-manifest.json").read_text(encoding="utf-8"))

    assert manifest["groupVersionId"] == str(version_id)
    assert manifest["manifestVersion"] == 1
    assert manifest["files"][0]["path"].endswith("/runtime.md")
    assert {item["chunkId"] for item in manifest["files"][0]["chunks"]} == {
        str(item.id) for item in artifact.chunks
    }
