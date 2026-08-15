from __future__ import annotations

import hashlib
import json
import sys
import uuid
from pathlib import Path

import pytest

from app.mcp.adapters.arrowhead import ArrowheadAdapter, ArrowheadDaemonConfig
from app.mcp.adapters.obsidian_mcp import ObsidianMcpAdapter
from app.mcp.lockfile import McpLock
from app.mcp.types import ProviderProcessConfig
from app.mcp.workspace import IsolatedWorkspaceManager

FAKE_NATIVE = Path(__file__).parents[1] / "fixtures" / "fake_obsidian_arrowhead_server.py"


def make_lock(tmp_path: Path) -> McpLock:
    digest = hashlib.sha256(FAKE_NATIVE.read_bytes()).hexdigest()
    lock_path = tmp_path / "mcp-lock.json"
    lock_path.write_text(
        json.dumps(
            {
                "lockVersion": 1,
                "providers": [
                    {
                        "id": "obsidian-mcp",
                        "version": "2.3.2",
                        "commit": "be70c6cc6ca6d1602973aa25a915a0722c9727bd",
                        "verified": True,
                        "transport": "stdio",
                        "artifact": {"sha256": digest},
                    },
                    {
                        "id": "arrowhead",
                        "version": "0.11.6",
                        "commit": "a42d09ecb453d6c43bfae0c71de54e149fe48d79",
                        "verified": True,
                        "transport": "stdio",
                        "artifact": {"sha256": digest},
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    return McpLock.load(lock_path)


def make_vault(tmp_path: Path, group_version: uuid.UUID) -> tuple[Path, uuid.UUID, uuid.UUID]:
    vault = tmp_path / "source-vault"
    (vault / "notes").mkdir(parents=True)
    (vault / "notes/runtime.md").write_text(
        "# Runtime\nfirst chunk\n# Detail\nsecond chunk\n", encoding="utf-8"
    )
    first = uuid.uuid4()
    second = uuid.uuid4()
    manifest_dir = vault / ".group-brain"
    manifest_dir.mkdir()
    (manifest_dir / "chunk-manifest.json").write_text(
        json.dumps(
            {
                "manifestVersion": 1,
                "groupVersionId": str(group_version),
                "files": [
                    {
                        "path": "notes/runtime.md",
                        "chunks": [
                            {
                                "chunkId": str(first),
                                "lineStart": 1,
                                "lineEnd": 2,
                            },
                            {
                                "chunkId": str(second),
                                "lineStart": 3,
                                "lineEnd": 4,
                            },
                        ],
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    return vault, first, second


def process_config(engine: str, version: str, role: str) -> ProviderProcessConfig:
    return ProviderProcessConfig(
        engine=engine,
        version=version,
        argv=(sys.executable, str(FAKE_NATIVE), "--role", role),
        artifact_path=FAKE_NATIVE,
        startup_timeout_seconds=1,
        query_timeout_seconds=1,
        benchmark_timeout_seconds=2,
    )


@pytest.mark.asyncio
async def test_obsidian_adapter_invokes_tantivy_and_maps_exact_line(tmp_path: Path) -> None:
    workspaces = IsolatedWorkspaceManager(tmp_path / "artifacts")
    adapter = ObsidianMcpAdapter(
        process_config("obsidian-mcp", "2.3.2", "obsidian"),
        make_lock(tmp_path),
        workspaces,
    )
    group_version = uuid.uuid4()
    source, _first, second = make_vault(tmp_path, group_version)
    workspace = workspaces.prepare(group_version, adapter.engine, source)
    configured = adapter.process_config(workspace)
    assert configured.environment["OBSIDIAN_EMBEDDINGS"] == "false"
    assert configured.environment["OBSIDIAN_WATCH"] == "false"
    assert configured.environment["OBSIDIAN_TOOLS"] == "search_text,vault_info"
    try:
        artifact = await adapter.build(group_version, workspace)
        results = await adapter.search(artifact, "Java runtime")
        assert [result.chunk_id for result in results] == [second]
        assert results[0].engine == "obsidian-mcp"
        assert results[0].native_score == 8.5
        assert results[0].score_kind == "bm25"
        assert "PRIVATE" not in results[0].matched_reason
        assert (await adapter.health()).healthy
    finally:
        await adapter.close()


@pytest.mark.asyncio
async def test_arrowhead_adapter_owns_fts_only_daemon_and_maps_note_chunks(
    tmp_path: Path,
) -> None:
    digest = hashlib.sha256(FAKE_NATIVE.read_bytes()).hexdigest()
    workspaces = IsolatedWorkspaceManager(tmp_path / "artifacts")
    adapter = ArrowheadAdapter(
        process_config("arrowhead", "0.11.6", "arrowhead"),
        ArrowheadDaemonConfig(
            argv=(sys.executable, str(FAKE_NATIVE), "--role", "daemon"),
            artifact_path=FAKE_NATIVE,
            sha256=digest,
        ),
        make_lock(tmp_path),
        workspaces,
    )
    group_version = uuid.uuid4()
    source, first, second = make_vault(tmp_path, group_version)
    workspace = workspaces.prepare(group_version, adapter.engine, source)
    try:
        artifact = await adapter.build(group_version, workspace)
        results = await adapter.search(artifact, "runtime")
        assert [result.chunk_id for result in results] == [first, second]
        assert [result.rank for result in results] == [1, 2]
        assert all(result.native_score == 3.25 for result in results)
        assert all("PRIVATE" not in result.matched_reason for result in results)
        status_path = workspace / ".arrowhead" / "daemon" / "status.json"
        assert status_path.exists()

        await adapter.destroy(artifact)
        assert not workspace.parent.exists()
    finally:
        await adapter.close()
