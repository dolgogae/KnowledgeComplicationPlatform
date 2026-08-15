from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

from app.mcp.adapters.descriptors import OBSIDIAN_MCP
from app.mcp.adapters.parsers import ProviderSearchHit, parse_obsidian_search
from app.mcp.adapters.rust_native import RustLexicalMcpAdapter
from app.mcp.lockfile import McpLock
from app.mcp.types import ProviderProcessConfig
from app.mcp.workspace import IsolatedWorkspaceManager


class ObsidianMcpAdapter(RustLexicalMcpAdapter):
    """obsidian-mcp v2.3.2 Tantivy-only adapter."""

    def __init__(
        self,
        config: ProviderProcessConfig,
        lock: McpLock,
        workspaces: IsolatedWorkspaceManager,
    ) -> None:
        super().__init__(OBSIDIAN_MCP, config, lock, workspaces)

    def process_config(self, workspace: Path) -> ProviderProcessConfig:
        runtime_data = workspace.parent / "runtime" / "obsidian-data"
        runtime_data.mkdir(parents=True, mode=0o700, exist_ok=True)
        environment = dict(self._config.environment)
        environment.update(
            {
                "OBSIDIAN_EMBEDDINGS": "false",
                "OBSIDIAN_EXCLUDE_PATHS": ".group-brain/**",
                "OBSIDIAN_LOG_LEVEL": "error",
                "OBSIDIAN_MCP_DATA": str(runtime_data),
                "OBSIDIAN_TANTIVY": "true",
                "OBSIDIAN_TOOLS": "search_text,vault_info",
                "OBSIDIAN_WATCH": "false",
            }
        )
        return replace(
            self._config,
            argv=(*self._config.argv, str(workspace)),
            environment=environment,
        )

    def parse_search(self, value: Mapping[str, object]) -> tuple[ProviderSearchHit, ...]:
        return parse_obsidian_search(value)

    def search_arguments(self, query: str) -> dict[str, object]:
        return {
            "query": query,
            "context_length": 0,
            "max_results": self._config.max_results,
            "fuzzy": False,
        }


OBSIDIAN_DESCRIPTOR = OBSIDIAN_MCP
