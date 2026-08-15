from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any


def emit(message: object) -> None:
    sys.stdout.write(json.dumps(message, separators=(",", ":")) + "\n")
    sys.stdout.flush()


parser = argparse.ArgumentParser()
parser.add_argument("--role", choices=("obsidian", "arrowhead", "daemon"), required=True)
arguments, remaining = parser.parse_known_args()

if arguments.role == "daemon":
    daemon_parser = argparse.ArgumentParser()
    daemon_parser.add_argument("--vault", required=True)
    daemon_parser.add_argument("--embedding-model", required=True)
    daemon_arguments = daemon_parser.parse_args(remaining)
    if daemon_arguments.embedding_model != "none":
        raise SystemExit("fixture requires lexical-only daemon")
    vault = Path(daemon_arguments.vault)
    note_count = sum(1 for path in vault.rglob("*.md") if not path.is_symlink())
    status_path = vault / ".arrowhead" / "daemon" / "status.json"
    status_path.parent.mkdir(parents=True, exist_ok=True)
    status_path.write_text(
        json.dumps(
            {
                "indexed_notes": note_count,
                "error_notes": 0,
                "activity": {"state": "idle"},
            }
        ),
        encoding="utf-8",
    )
    while True:
        time.sleep(1)

if arguments.role == "obsidian":
    if len(remaining) != 1:
        raise SystemExit("obsidian fixture requires one workspace")
    required = {
        "OBSIDIAN_EMBEDDINGS": "false",
        "OBSIDIAN_TANTIVY": "true",
        "OBSIDIAN_WATCH": "false",
        "OBSIDIAN_TOOLS": "search_text,vault_info",
    }
    if any(os.environ.get(key) != value for key, value in required.items()):
        raise SystemExit("obsidian fixture requires lexical-only environment")
else:
    arrowhead_parser = argparse.ArgumentParser()
    arrowhead_parser.add_argument("--vault", required=True)
    arrowhead_parser.add_argument("--config", required=True)
    arrowhead_parser.add_argument("--mcp", action="store_true")
    arrowhead_arguments = arrowhead_parser.parse_args(remaining)
    if not arrowhead_arguments.mcp:
        raise SystemExit("arrowhead fixture requires MCP mode")
    config_text = Path(arrowhead_arguments.config).read_text(encoding="utf-8")
    if 'embedding_model = ""' not in config_text:
        raise SystemExit("arrowhead fixture requires disabled semantic model")

for line in sys.stdin:
    request: dict[str, Any] = json.loads(line)
    if "id" not in request:
        continue
    request_id = request["id"]
    method = request.get("method")
    if method == "initialize":
        result: object = {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": arguments.role, "version": "fixture"},
        }
    elif method == "tools/list":
        name = "search_text" if arguments.role == "obsidian" else "search_fts"
        result = {"tools": [{"name": name, "description": name, "inputSchema": {"type": "object"}}]}
    elif method == "tools/call":
        params = request.get("params", {})
        tool = params.get("name") if isinstance(params, dict) else None
        if arguments.role == "obsidian" and tool == "search_text":
            result = {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(
                            [
                                {
                                    "path": "notes/runtime.md",
                                    "score": 8.5,
                                    "matches": [{"line": 2, "context": "PRIVATE"}],
                                }
                            ]
                        ),
                    }
                ]
            }
        elif arguments.role == "arrowhead" and tool == "search_fts":
            result = {
                "structuredContent": {
                    "results": [
                        {
                            "relativePath": "notes/runtime.md",
                            "bm25": 3.25,
                            "preview": "PRIVATE",
                        }
                    ]
                }
            }
        else:
            result = {"isError": True, "content": [{"type": "text", "text": "unknown"}]}
    else:
        emit(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {"code": -32601, "message": "unknown method"},
            }
        )
        continue
    emit({"jsonrpc": "2.0", "id": request_id, "result": result})
