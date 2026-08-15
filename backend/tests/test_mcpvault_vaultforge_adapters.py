from __future__ import annotations

import hashlib
import json
import shutil
import sys
import uuid
from pathlib import Path

import pytest

from app.mcp.adapters.manifest import ChunkManifest
from app.mcp.adapters.mcpvault import McpVaultAdapter
from app.mcp.adapters.native_search import ProviderInstallation
from app.mcp.adapters.parsers import parse_mcpvault_search, parse_vaultforge_search
from app.mcp.adapters.vaultforge import VaultForgeAdapter
from app.mcp.errors import ProviderProtocolError
from app.mcp.lockfile import McpLock, repository_lock_path
from app.mcp.workspace import IsolatedWorkspaceManager

FAKE_NATIVE_SERVER = Path(__file__).parent / "fixtures" / "fake_native_mcp_server.py"
FIRST_CHUNK = uuid.UUID("00000000-0000-0000-0000-000000000101")
SECOND_CHUNK = uuid.UUID("00000000-0000-0000-0000-000000000102")
RUNTIME_ROOT = Path(__file__).parents[2] / "providers" / "npm-runtime"
NODE = shutil.which("node")


def make_lock(tmp_path: Path, engine: str, version: str) -> McpLock:
    digest = hashlib.sha256(FAKE_NATIVE_SERVER.read_bytes()).hexdigest()
    path = tmp_path / f"{engine}-lock.json"
    path.write_text(
        json.dumps(
            {
                "lockVersion": 1,
                "providers": [
                    {
                        "id": engine,
                        "version": version,
                        "commit": "a" * 40,
                        "verified": True,
                        "transport": "stdio",
                        "artifact": {"sha256": digest},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    return McpLock.load(path)


def make_vault(tmp_path: Path, group_version: uuid.UUID) -> Path:
    vault = tmp_path / "frozen-vault"
    vault.mkdir()
    (vault / "runtime.md").write_text(
        "# Runtime\n\nBuild service requires Java 17.\nMore evidence.\n",
        encoding="utf-8",
    )
    manifest = vault / ".group-brain" / "chunk-manifest.json"
    manifest.parent.mkdir()
    manifest.write_text(
        json.dumps(
            {
                "manifestVersion": 1,
                "groupVersionId": str(group_version),
                "files": [
                    {
                        "path": "runtime.md",
                        "chunks": [
                            {"chunkId": str(FIRST_CHUNK), "lineStart": 1, "lineEnd": 3},
                            {"chunkId": str(SECOND_CHUNK), "lineStart": 4, "lineEnd": 6},
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    return vault


def installation(engine: str, variant: str = "compact") -> ProviderInstallation:
    return ProviderInstallation(
        Path(sys.executable),
        FAKE_NATIVE_SERVER.resolve(),
        "sha512-fixture==",
        ("--engine", engine, "--variant", variant),
    )


def test_repository_lock_contains_verified_exact_pair() -> None:
    raw = json.loads(repository_lock_path().read_text(encoding="utf-8"))
    providers = {provider["id"]: provider for provider in raw["providers"]}

    assert providers["mcpvault"]["commit"] == "cceee7cf3e8c6c3969080fc54f0d52c881895f29"
    assert providers["mcpvault"]["tag"] is None
    assert providers["mcpvault"]["artifact"]["npmIntegrity"].startswith("sha512-")
    assert providers["mcpvault"]["verified"] is True
    assert providers["vaultforge"]["tag"] == "v1.0.3"
    assert providers["vaultforge"]["commit"] == "3aeed5aff09b8fac06e4033df494d98e37d7188f"
    assert providers["vaultforge"]["verified"] is True


def test_native_output_variants_parse_without_preserving_note_content() -> None:
    mcpvault_text = {
        "content": [
            {
                "type": "text",
                "text": json.dumps([{"p": "runtime.md", "ex": "PRIVATE NOTE", "mc": 2, "ln": 3}]),
            }
        ]
    }
    mcpvault_structured = {
        "structuredContent": {
            "results": [{"path": "runtime.md", "excerpt": "PRIVATE NOTE", "matchCount": 2}]
        }
    }
    vaultforge_hits = {
        "content": [
            {
                "type": "text",
                "text": json.dumps(
                    {"hits": [{"path": "runtime.md", "score": 0.9, "snippet": "PRIVATE"}]}
                ),
            }
        ]
    }
    vaultforge_legacy = {
        "content": [
            {
                "type": "text",
                "text": json.dumps(
                    {"results": [{"path": "runtime.md", "match_count": 4, "matches": []}]}
                ),
            }
        ]
    }

    parsed = (
        *parse_mcpvault_search(mcpvault_text),
        *parse_mcpvault_search(mcpvault_structured),
        *parse_vaultforge_search(vaultforge_hits),
        *parse_vaultforge_search(vaultforge_legacy),
    )
    assert [item.native_score for item in parsed] == [2, 2, 0.9, 4]
    assert all(not hasattr(item, "snippet") and not hasattr(item, "excerpt") for item in parsed)


@pytest.mark.asyncio
@pytest.mark.parametrize("variant", ["compact", "structured"])
async def test_mcpvault_invokes_read_only_native_tool_and_maps_line_to_chunk(
    tmp_path: Path, variant: str
) -> None:
    group_version = uuid.uuid4()
    workspaces = IsolatedWorkspaceManager(tmp_path / "artifacts")
    adapter = McpVaultAdapter(
        installation("mcpvault", variant),
        make_lock(tmp_path, "mcpvault", "0.15.0"),
        workspaces,
    )
    workspace = workspaces.prepare(group_version, "mcpvault", make_vault(tmp_path, group_version))
    artifact = await adapter.build(group_version, workspace)
    results = await adapter.search(artifact, "java runtime")

    assert [result.chunk_id for result in results] == [FIRST_CHUNK]
    assert results[0].native_score == 3
    assert results[0].score_kind == "match-count"
    assert "PRIVATE" not in results[0].matched_reason
    assert artifact.metadata["mappedChunkCount"] == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("variant", "score", "score_kind"),
    [("compact", 0.91, "normalized-bm25"), ("legacy", 4, "match-count")],
)
async def test_vaultforge_builds_index_invokes_smart_search_and_maps_file_chunks(
    tmp_path: Path, variant: str, score: float, score_kind: str
) -> None:
    group_version = uuid.uuid4()
    workspaces = IsolatedWorkspaceManager(tmp_path / "artifacts")
    adapter = VaultForgeAdapter(
        installation("vaultforge", variant),
        make_lock(tmp_path, "vaultforge", "1.0.3"),
        workspaces,
    )
    workspace = workspaces.prepare(group_version, "vaultforge", make_vault(tmp_path, group_version))
    artifact = await adapter.build(group_version, workspace)
    results = await adapter.search(artifact, "java runtime")

    assert (workspace / ".vaultforge" / "search-index.json").exists()
    assert [result.chunk_id for result in results] == [FIRST_CHUNK, SECOND_CHUNK]
    assert all(result.native_score == score for result in results)
    assert all(result.score_kind == score_kind for result in results)
    assert all("PRIVATE" not in result.matched_reason for result in results)


def test_chunk_manifest_rejects_cross_version_and_unsafe_provider_path(tmp_path: Path) -> None:
    group_version = uuid.uuid4()
    vault = make_vault(tmp_path, group_version)
    manifest = ChunkManifest.load(vault, group_version)

    with pytest.raises(ProviderProtocolError, match="another Group version"):
        ChunkManifest.load(vault, uuid.uuid4())
    with pytest.raises(ProviderProtocolError, match="unsafe"):
        manifest.chunks_for("../private.md")
    with pytest.raises(ProviderProtocolError, match="outside"):
        manifest.chunks_for("unapproved.md")


def test_parser_rejects_nonfinite_score_and_unstructured_private_text() -> None:
    with pytest.raises(ProviderProtocolError, match="finite"):
        parse_vaultforge_search(
            {"structuredContent": {"hits": [{"path": "runtime.md", "score": float("nan")}]}}
        )
    with pytest.raises(ProviderProtocolError, match="no JSON"):
        parse_mcpvault_search(
            {"content": [{"type": "text", "text": "raw private note without structure"}]}
        )


@pytest.mark.asyncio
@pytest.mark.skipif(
    NODE is None or not (RUNTIME_ROOT / "node_modules").is_dir(),
    reason="run scripts/install-mcp-providers.sh for the pinned-provider smoke test",
)
@pytest.mark.parametrize("engine", ["mcpvault", "vaultforge"])
async def test_installed_pinned_provider_native_smoke(tmp_path: Path, engine: str) -> None:
    assert NODE is not None
    group_version = uuid.uuid4()
    workspaces = IsolatedWorkspaceManager(tmp_path / "artifacts")
    if engine == "mcpvault":
        entry = RUNTIME_ROOT / "node_modules/@bitbonsai/mcpvault/dist/server.js"
        provider = McpVaultAdapter(
            ProviderInstallation(
                Path(NODE).resolve(),
                entry.resolve(),
                "sha512-5Fc1//j7MI8mWJ/X4oQM+rHw0fdzeYcSM8AZPSevLWO3GNEYMNYpHK4cl12PFDoJSVtBqHg6YbfuFkETZq73Zw==",
            ),
            McpLock.load(repository_lock_path()),
            workspaces,
        )
    else:
        entry = RUNTIME_ROOT / "node_modules/@blacksmithers/vaultforge/dist/index.js"
        provider = VaultForgeAdapter(
            ProviderInstallation(
                Path(NODE).resolve(),
                entry.resolve(),
                "sha512-GRRqvi2w+W1uOTiJpRKG4QJrazXIlqqpcZuU2vZmM9Z4fVvrMj0ZABZoAHS+gBrC6ckARhzx/yfzN7Ld7rzO/w==",
            ),
            McpLock.load(repository_lock_path()),
            workspaces,
        )
    workspace = workspaces.prepare(group_version, engine, make_vault(tmp_path, group_version))
    artifact = await provider.build(group_version, workspace)
    results = await provider.search(artifact, "Java")

    assert results
    assert all(result.chunk_id in {FIRST_CHUNK, SECOND_CHUNK} for result in results)
    assert all("requires Java 17" not in result.matched_reason for result in results)
