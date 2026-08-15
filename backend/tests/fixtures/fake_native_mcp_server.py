#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any


def run_daemon(unknown: list[str]) -> None:
    vault = Path(unknown[unknown.index("--vault") + 1])
    model = unknown[unknown.index("--embedding-model") + 1]
    if model != "none":
        raise SystemExit(12)
    status_dir = vault / ".arrowhead" / "daemon"
    status_dir.mkdir(parents=True, exist_ok=True)
    note_count = sum(1 for path in vault.rglob("*.md") if not path.is_symlink())
    (status_dir / "status.json").write_text(
        json.dumps(
            {
                "version": 1,
                "indexed_notes": note_count,
                "error_notes": 0,
                "activity": {"state": "idle", "queued_jobs": 0},
            }
        ),
        encoding="utf-8",
    )
    while True:
        time.sleep(60)


def send(request_id: object, result: object) -> None:
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": request_id, "result": result}) + "\n")
    sys.stdout.flush()


def run_mcp(role: str, variant: str) -> None:
    if role == "obsidian":
        expected = {
            "OBSIDIAN_EMBEDDINGS": "false",
            "OBSIDIAN_TANTIVY": "true",
            "OBSIDIAN_TOOLS": "search_text,vault_info",
            "OBSIDIAN_WATCH": "false",
        }
        if any(os.environ.get(key) != value for key, value in expected.items()):
            raise SystemExit(13)
    for line in sys.stdin:
        request: dict[str, Any] = json.loads(line)
        if "id" not in request:
            continue
        method = request.get("method")
        if method == "initialize":
            send(
                request["id"],
                {
                    "protocolVersion": request["params"]["protocolVersion"],
                    "serverInfo": {"name": role, "version": "test"},
                    "capabilities": {"tools": {}},
                },
            )
        elif method == "tools/list":
            tool = "search_text" if role == "obsidian" else "search_fts"
            send(request["id"], {"tools": [{"name": tool, "inputSchema": {}}]})
        elif method == "ping":
            send(request["id"], {})
        elif method == "tools/call" and role == "obsidian":
            result = [
                {
                    "path": "notes/runtime.md",
                    "score": 8.5,
                    "matches": [
                        {
                            "line": 3,
                            "context": "PRIVATE FULL NOTE CONTENT",
                            "match_start": 0,
                            "match_end": 7,
                        }
                    ],
                }
            ]
            send(
                request["id"],
                {"content": [{"type": "text", "text": json.dumps(result)}]},
            )
        elif method == "tools/call" and role == "arrowhead":
            key = "structured_content" if variant == "snake" else "structuredContent"
            send(
                request["id"],
                {
                    key: {
                        "total": 1,
                        "results": [
                            {
                                "noteId": str(uuid.UUID(int=99)),
                                "relativePath": "notes/runtime.md",
                                "score": 0.7,
                                "bm25": 3.25,
                                "preview": "PRIVATE FULL NOTE CONTENT",
                            }
                        ],
                    },
                    "content": [],
                },
            )
        else:
            raise SystemExit(14)


def main() -> None:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--role", required=True)
    parser.add_argument("--variant", default="camel")
    args, unknown = parser.parse_known_args()
    if args.role == "daemon":
        run_daemon(unknown)
    else:
        run_mcp(args.role, args.variant)


if __name__ == "__main__":
    main()
