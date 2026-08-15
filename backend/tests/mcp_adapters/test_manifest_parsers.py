from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest

from app.mcp.adapters.descriptors import ARROWHEAD, OBSIDIAN_MCP
from app.mcp.adapters.manifest import FrozenVaultChunkManifest
from app.mcp.adapters.parsers import parse_arrowhead_search, parse_obsidian_search
from app.mcp.errors import ProviderProtocolError, WorkspaceSecurityError


def write_manifest(vault: Path) -> tuple[uuid.UUID, uuid.UUID]:
    first = uuid.uuid4()
    second = uuid.uuid4()
    (vault / "notes").mkdir(parents=True)
    (vault / "notes/runtime.md").write_text("one\ntwo\nthree\nfour\n", encoding="utf-8")
    manifest_dir = vault / ".group-brain"
    manifest_dir.mkdir()
    (manifest_dir / "chunks.json").write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "chunks": [
                    {
                        "chunkId": str(first),
                        "path": "notes/runtime.md",
                        "lineStart": 1,
                        "lineEnd": 2,
                    },
                    {
                        "chunkId": str(second),
                        "path": "notes/runtime.md",
                        "lineStart": 3,
                        "lineEnd": 4,
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    return first, second


def test_descriptors_record_annotated_tag_and_peeled_commit() -> None:
    assert OBSIDIAN_MCP.tag_object == "a89817009cee7388bdeabf9ef5a8e8fb84726772"
    assert OBSIDIAN_MCP.commit == "be70c6cc6ca6d1602973aa25a915a0722c9727bd"
    assert ARROWHEAD.tag_object == "afcb15e92819338e6e30f7034918d94c1936886a"
    assert ARROWHEAD.commit == "a42d09ecb453d6c43bfae0c71de54e149fe48d79"
    assert OBSIDIAN_MCP.semantic_mode == ARROWHEAD.semantic_mode == "disabled"


def test_manifest_maps_native_line_to_exact_canonical_chunk(tmp_path: Path) -> None:
    first, second = write_manifest(tmp_path)
    manifest = FrozenVaultChunkManifest.load(tmp_path)

    assert [item.chunk_id for item in manifest.resolve("notes/runtime.md", (4,))] == [second]
    assert [item.chunk_id for item in manifest.resolve("notes/runtime", ())] == [first, second]


def test_manifest_rejects_note_symlink_escape(tmp_path: Path) -> None:
    outside = tmp_path.parent / f"{tmp_path.name}-outside.md"
    outside.write_text("private", encoding="utf-8")
    chunk_id = uuid.uuid4()
    (tmp_path / "escape.md").symlink_to(outside)
    manifest_dir = tmp_path / ".group-brain"
    manifest_dir.mkdir()
    (manifest_dir / "chunks.json").write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "chunks": [
                    {
                        "chunkId": str(chunk_id),
                        "path": "escape.md",
                        "lineStart": 1,
                        "lineEnd": 1,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(WorkspaceSecurityError, match="escapes"):
        FrozenVaultChunkManifest.load(tmp_path)


@pytest.mark.parametrize("structured_key", ["structuredContent", "structured_content"])
def test_arrowhead_parser_accepts_native_structured_variants(structured_key: str) -> None:
    response = {
        structured_key: {
            "total": 1,
            "results": [
                {
                    "noteId": "runtime",
                    "relativePath": "notes/runtime.md",
                    "score": 0.8,
                    "bm25": 4.25,
                    "preview": "full private preview must not be propagated",
                }
            ],
        },
        "content": [],
    }

    assert parse_arrowhead_search(response)[0].native_score == 4.25
    assert parse_arrowhead_search(response)[0].path == "notes/runtime.md"


def test_obsidian_parser_accepts_json_text_and_zero_based_lines() -> None:
    response = {
        "content": [
            {
                "type": "text",
                "text": json.dumps(
                    [
                        {
                            "path": "notes/runtime.md",
                            "score": 7.5,
                            "matches": [
                                {
                                    "line": 3,
                                    "context": "private note text is discarded",
                                    "match_start": 0,
                                    "match_end": 7,
                                }
                            ],
                        }
                    ]
                ),
            }
        ]
    }

    hit = parse_obsidian_search(response)[0]
    assert hit.lines == (4,)
    assert hit.native_score == 7.5
    assert not hasattr(hit, "context")


def test_parsers_reject_non_finite_scores() -> None:
    response = {
        "structuredContent": {"results": [{"relativePath": "note.md", "bm25": float("nan")}]}
    }
    with pytest.raises(ProviderProtocolError, match="non-finite"):
        parse_arrowhead_search(response)
