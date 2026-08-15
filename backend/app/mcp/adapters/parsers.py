from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any

from app.mcp.errors import ProviderProtocolError


@dataclass(frozen=True, slots=True)
class NativeSearchHit:
    path: str
    native_score: float | None
    lines: tuple[int, ...] = ()


def _object(value: object, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ProviderProtocolError(f"{label} must be an object")
    return value


def _score(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ProviderProtocolError("provider returned an invalid native score")
    result = float(value)
    if not math.isfinite(result):
        raise ProviderProtocolError("provider returned a non-finite native score")
    return result


def unwrap_tool_result(value: object) -> object:
    result = _object(value, "tools/call result")
    if result.get("isError") is True or result.get("is_error") is True:
        raise ProviderProtocolError("provider search tool returned an error")
    for key in ("structuredContent", "structured_content"):
        if key in result and result[key] is not None:
            return result[key]
    content = result.get("content")
    if not isinstance(content, list):
        raise ProviderProtocolError("provider tool result has no structured or text content")
    for block in content:
        if isinstance(block, dict) and block.get("type") == "text":
            text = block.get("text")
            if isinstance(text, str):
                try:
                    return json.loads(text)
                except json.JSONDecodeError as exc:
                    raise ProviderProtocolError("provider tool text content is not JSON") from exc
    raise ProviderProtocolError("provider tool result has no JSON text content")


def parse_obsidian_search(value: object) -> tuple[NativeSearchHit, ...]:
    raw = unwrap_tool_result(value)
    if isinstance(raw, dict):
        raw = raw.get("results")
    if not isinstance(raw, list):
        raise ProviderProtocolError("obsidian-mcp search response must be a list")
    hits: list[NativeSearchHit] = []
    for item_value in raw:
        item = _object(item_value, "obsidian-mcp search hit")
        path = item.get("path", item.get("filePath"))
        if not isinstance(path, str):
            raise ProviderProtocolError("obsidian-mcp search hit has no path")
        raw_matches = item.get("matches", [])
        if not isinstance(raw_matches, list):
            raise ProviderProtocolError("obsidian-mcp matches must be a list")
        lines: list[int] = []
        for match_value in raw_matches:
            match = _object(match_value, "obsidian-mcp match")
            raw_line = match.get("line", match.get("lineNumber"))
            if isinstance(raw_line, int) and not isinstance(raw_line, bool) and raw_line >= 0:
                # Upstream v2.3.2 uses zero-based lines; lineNumber variants are also
                # treated as zero-based to avoid granting a broader chunk than necessary.
                lines.append(raw_line + 1)
        hits.append(NativeSearchHit(path, _score(item.get("score")), tuple(lines)))
    return tuple(hits)


def parse_arrowhead_search(value: object) -> tuple[NativeSearchHit, ...]:
    raw = unwrap_tool_result(value)
    if isinstance(raw, dict):
        raw = raw.get("results")
    if not isinstance(raw, list):
        raise ProviderProtocolError("Arrowhead search response must contain results")
    hits: list[NativeSearchHit] = []
    for item_value in raw:
        item = _object(item_value, "Arrowhead search hit")
        path = item.get("relativePath", item.get("relative_path", item.get("path")))
        if not isinstance(path, str):
            path = item.get("noteId", item.get("note_id"))
        if not isinstance(path, str):
            raise ProviderProtocolError("Arrowhead search hit has no path or note id")
        native_score = item.get("bm25", item.get("bm25Score", item.get("score")))
        hits.append(NativeSearchHit(path, _score(native_score)))
    return tuple(hits)
