from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def emit(message: object) -> None:
    sys.stdout.write(json.dumps(message, separators=(",", ":")) + "\n")
    sys.stdout.flush()


parser = argparse.ArgumentParser()
parser.add_argument("--engine", choices=("mcpvault", "vaultforge"), required=True)
parser.add_argument("--variant", default="compact")
parser.add_argument("--read-only", action="store_true")
arguments, remaining = parser.parse_known_args()
if len(remaining) != 1:
    raise SystemExit("exactly one workspace is required")
workspace = Path(remaining[0])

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
            "serverInfo": {"name": arguments.engine, "version": "fixture"},
        }
    elif method == "tools/list":
        tools = (
            ["search_notes"]
            if arguments.engine == "mcpvault"
            else [
                "smart_search",
                "search_reindex",
            ]
        )
        result = {
            "tools": [
                {"name": name, "description": name, "inputSchema": {"type": "object"}}
                for name in tools
            ]
        }
    elif method == "tools/call":
        emit(
            {
                "jsonrpc": "2.0",
                "method": "notifications/message",
                "params": {"level": "info", "data": "fixture progress"},
            }
        )
        tool = request.get("params", {}).get("name")
        if tool == "search_reindex":
            cache = workspace / ".vaultforge" / "search-index.json"
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text('{"fixture":true}', encoding="utf-8")
            result = {"content": [{"type": "text", "text": '{"indexed":1}'}]}
        elif tool == "search_notes":
            compact = [{"p": "runtime.md", "t": "Runtime", "ex": "PRIVATE", "mc": 3, "ln": 3}]
            verbose = [
                {
                    "path": "runtime.md",
                    "title": "Runtime",
                    "excerpt": "PRIVATE",
                    "matchCount": 3,
                    "lineNumber": 3,
                }
            ]
            if arguments.variant == "structured":
                result = {
                    "structuredContent": {"results": verbose},
                    "content": [{"type": "text", "text": "FULL PRIVATE NOTE"}],
                }
            else:
                result = {"content": [{"type": "text", "text": json.dumps(compact)}]}
        elif tool == "smart_search":
            hits = [
                {
                    "path": "runtime.md",
                    "title": "Runtime",
                    "score": 0.91,
                    "snippet": "FULL PRIVATE NOTE",
                    "tags": [],
                }
            ]
            if arguments.variant == "legacy":
                result = {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(
                                {"results": [{"path": "runtime.md", "match_count": 4}]}
                            ),
                        }
                    ]
                }
            else:
                result = {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps({"query": "java", "count": 1, "hits": hits}),
                        }
                    ]
                }
        else:
            result = {"content": [{"type": "text", "text": "unknown tool"}], "isError": True}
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
