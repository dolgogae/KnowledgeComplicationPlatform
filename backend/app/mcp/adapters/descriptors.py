from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ProviderDescriptor:
    engine: str
    version: str
    tag: str
    tag_object: str
    commit: str
    repository: str
    protocol_version: str
    search_tool: str
    score_kind: str
    semantic_mode: str = "disabled"


OBSIDIAN_MCP = ProviderDescriptor(
    engine="obsidian-mcp",
    version="2.3.2",
    tag="v2.3.2",
    tag_object="a89817009cee7388bdeabf9ef5a8e8fb84726772",
    commit="be70c6cc6ca6d1602973aa25a915a0722c9727bd",
    repository="https://github.com/lstpsche/obsidian-mcp",
    protocol_version="2025-11-25",
    search_tool="search_text",
    score_kind="bm25",
)

ARROWHEAD = ProviderDescriptor(
    engine="arrowhead",
    version="0.11.6",
    tag="v0.11.6",
    tag_object="afcb15e92819338e6e30f7034918d94c1936886a",
    commit="a42d09ecb453d6c43bfae0c71de54e149fe48d79",
    repository="https://github.com/totocaster/arrowhead",
    protocol_version="2025-06-18",
    search_tool="search_fts",
    score_kind="bm25",
)
