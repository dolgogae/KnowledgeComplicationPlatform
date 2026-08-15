#!/usr/bin/env python3
"""Small hostile/healthy JSON-RPC peer used by MCP kernel tests."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any


def response(request_id: object, result: object, *, partial: bool) -> None:
    encoded = json.dumps(
        {"jsonrpc": "2.0", "id": request_id, "result": result}, separators=(",", ":")
    ).encode()
    if partial:
        midpoint = len(encoded) // 2
        sys.stdout.buffer.write(encoded[:midpoint])
        sys.stdout.buffer.flush()
        time.sleep(0.01)
        sys.stdout.buffer.write(encoded[midpoint:] + b"\n")
    else:
        sys.stdout.buffer.write(encoded + b"\n")
    sys.stdout.buffer.flush()


def handle(request: dict[str, Any], mode: str, score: float) -> object:
    method = request.get("method")
    params = request.get("params", {})
    if method == "capabilities":
        return {"operations": ["build", "search", "health", "destroy"]}
    if method == "health":
        return {"healthy": True}
    if method == "build":
        if mode == "build-error":
            raise RuntimeError("deliberate build failure")
        if mode == "malicious-path":
            return {"location": "/etc/passwd"}
        workspace = Path(params["isolatedWorkspace"])
        artifact = workspace.parent / "artifacts"
        artifact.mkdir()
        (artifact / "index.json").write_text(
            json.dumps({"groupVersion": params["groupVersion"]}), encoding="utf-8"
        )
        return {"location": "artifacts", "metadata": {"pid": os.getpid()}}
    if method == "search":
        if mode == "hang":
            time.sleep(60)
        if mode == "crash":
            sys.stderr.write("provider-crash:" + ("x" * 100_000))
            sys.stderr.flush()
            os._exit(17)
        count = 75 if mode == "too-many" else 2
        return [
            {
                "chunkId": str(uuid.UUID(int=index + 1)),
                "rank": count - index,
                "nativeScore": score - index,
                "scoreKind": "fake-native",
                "matchedReason": f"matched token {index}",
            }
            for index in range(count)
        ]
    if method == "destroy":
        return {"destroyed": True}
    raise RuntimeError(f"unsupported method {method}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", default="normal")
    parser.add_argument("--score", type=float, default=10.0)
    args = parser.parse_args()
    for line in sys.stdin.buffer:
        request: dict[str, Any] = json.loads(line)
        try:
            result = handle(request, args.mode, args.score)
        except RuntimeError as exc:
            payload = {
                "jsonrpc": "2.0",
                "id": request.get("id"),
                "error": {"code": -32000, "message": str(exc)},
            }
            sys.stdout.write(json.dumps(payload) + "\n")
            sys.stdout.flush()
            continue
        response(request.get("id"), result, partial=args.mode == "partial")


if __name__ == "__main__":
    main()
