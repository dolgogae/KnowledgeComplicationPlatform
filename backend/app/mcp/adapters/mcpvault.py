from __future__ import annotations

from collections.abc import Mapping

from app.mcp.adapters.native_search import (
    ClientFactory,
    NativeSearchDescriptor,
    NativeSearchMcpAdapter,
    ProviderInstallation,
)
from app.mcp.adapters.parsers import parse_mcpvault_search
from app.mcp.lockfile import McpLock
from app.mcp.workspace import IsolatedWorkspaceManager

MCPVAULT_DESCRIPTOR = NativeSearchDescriptor(
    engine="mcpvault",
    package="@bitbonsai/mcpvault",
    version="0.15.0",
    commit="cceee7cf3e8c6c3969080fc54f0d52c881895f29",
    search_tool="search_notes",
    build_tool=None,
    fixed_arguments=("--read-only",),
)


def _search_arguments(query: str, maximum: int) -> Mapping[str, object]:
    return {
        "query": query,
        "limit": min(maximum, 20),
        "searchContent": True,
        "searchFrontmatter": False,
        "caseSensitive": False,
        "prettyPrint": False,
    }


class McpVaultAdapter(NativeSearchMcpAdapter):
    def __init__(
        self,
        installation: ProviderInstallation,
        lock: McpLock,
        workspaces: IsolatedWorkspaceManager,
        *,
        client_factory: ClientFactory | None = None,
        max_results: int = 40,
    ) -> None:
        super().__init__(
            MCPVAULT_DESCRIPTOR,
            installation,
            lock,
            workspaces,
            parse_mcpvault_search,
            _search_arguments,
            **({} if client_factory is None else {"client_factory": client_factory}),
            max_results=max_results,
        )
