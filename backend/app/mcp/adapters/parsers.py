from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.mcp.errors import ProviderProtocolError

MAX_TOOL_TEXT_BYTES = 524_288


@dataclass(frozen=True, slots=True)
class ProviderSearchHit:
    path: str
    native_score: float | None
    score_kind: str
    line: int | None = None


def _json_payload(result: Mapping[str, Any]) -> object:
    structured = result.get("structuredContent")
    if isinstance(structured, (dict, list)):
        return structured
    content = result.get("content")
    if not isinstance(content, list):
        raise ProviderProtocolError("native MCP tool result has no content")
    for block in content:
        if not isinstance(block, dict) or block.get("type") != "text":
            continue
        text = block.get("text")
        if not isinstance(text, str):
            raise ProviderProtocolError("native MCP text block is invalid")
        if len(text.encode("utf-8")) > MAX_TOOL_TEXT_BYTES:
            raise ProviderProtocolError("native MCP tool text exceeds adapter limit")
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            continue
    raise ProviderProtocolError("native MCP tool result contains no JSON payload")


def _result_list(payload: object, keys: Sequence[str]) -> list[object]:
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        raise ProviderProtocolError("provider search payload must be an object or list")
    current: object = payload
    if isinstance(payload.get("data"), dict):
        current = payload["data"]
    if not isinstance(current, dict):
        raise ProviderProtocolError("provider search payload data must be an object")
    for key in keys:
        value = current.get(key)
        if isinstance(value, list):
            return value
    raise ProviderProtocolError("provider search payload has no result list")


def _score(value: object, label: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ProviderProtocolError(f"provider {label} must be numeric")
    score = float(value)
    if not math.isfinite(score):
        raise ProviderProtocolError(f"provider {label} must be finite")
    return score


def _line(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ProviderProtocolError("provider result line must be a non-negative integer")
    return value


def parse_mcpvault_search(result: Mapping[str, Any]) -> tuple[ProviderSearchHit, ...]:
    raw_results = _result_list(_json_payload(result), ("results", "hits"))
    parsed: list[ProviderSearchHit] = []
    for item in raw_results:
        if not isinstance(item, dict):
            raise ProviderProtocolError("MCPVault search result must be an object")
        path = item.get("p", item.get("path"))
        if not isinstance(path, str):
            raise ProviderProtocolError("MCPVault search result has no path")
        parsed.append(
            ProviderSearchHit(
                path=path,
                native_score=_score(
                    item.get("mc", item.get("matchCount", item.get("score"))),
                    "MCPVault match count",
                ),
                score_kind="match-count",
                line=_line(item.get("ln", item.get("lineNumber"))),
            )
        )
    return tuple(parsed)


def parse_vaultforge_search(result: Mapping[str, Any]) -> tuple[ProviderSearchHit, ...]:
    raw_results = _result_list(_json_payload(result), ("hits", "results"))
    parsed: list[ProviderSearchHit] = []
    for item in raw_results:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            raise ProviderProtocolError("VaultForge search result has no path")
        if "score" in item:
            score = _score(item.get("score"), "VaultForge score")
            score_kind = "normalized-bm25"
        else:
            score = _score(item.get("match_count"), "VaultForge match count")
            score_kind = "match-count"
        parsed.append(
            ProviderSearchHit(
                path=item["path"],
                native_score=score,
                score_kind=score_kind,
            )
        )
    return tuple(parsed)
