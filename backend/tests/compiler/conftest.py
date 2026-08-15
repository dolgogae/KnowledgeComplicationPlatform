from __future__ import annotations

import uuid
from datetime import UTC, datetime

from app.compiler.domain import CompileInput, GrantSnapshot, VaultMarkdownFile
from app.compiler.pipeline import KnowledgeCompiler

NOW = datetime(2026, 8, 15, 12, tzinfo=UTC)


def make_grant(
    alias: str,
    content: str,
    *,
    state: str = "ACTIVE",
    path: str = "runtime.md",
    revision_at: datetime = NOW,
    reliability: float = 0.8,
) -> GrantSnapshot:
    seed = f"{alias}:{state}:{path}:{content}"
    return GrantSnapshot(
        grant_id=uuid.uuid5(uuid.NAMESPACE_URL, f"grant:{seed}"),
        vault_source_id=uuid.uuid5(uuid.NAMESPACE_URL, f"vault:{alias}"),
        vault_alias=alias,
        state=state,
        revision_id=uuid.uuid5(uuid.NAMESPACE_URL, f"revision:{seed}"),
        revision_at=revision_at,
        files=(
            VaultMarkdownFile(
                file_revision_id=uuid.uuid5(uuid.NAMESPACE_URL, f"file:{seed}"),
                path=path,
                content=content,
            ),
        ),
        reliability=reliability,
    )


def make_input(
    compiler: KnowledgeCompiler, *grants: GrantSnapshot, policy_epoch: int = 4
) -> CompileInput:
    return CompileInput(
        group_id=uuid.uuid5(uuid.NAMESPACE_URL, "group:on-prem-devops"),
        policy_epoch=policy_epoch,
        compiled_at=NOW,
        grants=tuple(grants),
        model_ids=compiler.model_ids,
        prompt_version=compiler.extraction_provider.prompt_version,
    )
