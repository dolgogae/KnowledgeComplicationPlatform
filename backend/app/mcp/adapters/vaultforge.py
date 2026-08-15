from __future__ import annotations

from collections.abc import Mapping

from app.mcp.adapters.native_search import (
    ClientFactory,
    NativeSearchDescriptor,
    NativeSearchMcpAdapter,
    ProviderInstallation,
)
from app.mcp.adapters.parsers import parse_vaultforge_search
from app.mcp.lockfile import McpLock
from app.mcp.workspace import IsolatedWorkspaceManager

VAULTFORGE_DESCRIPTOR = NativeSearchDescriptor(
    engine="vaultforge",
    package="@blacksmithers/vaultforge",
    version="1.0.3",
    commit="3aeed5aff09b8fac06e4033df494d98e37d7188f",
    search_tool="smart_search",
    build_tool="search_reindex",
    fixed_arguments=(),
)


def _search_arguments(query: str, maximum: int) -> Mapping[str, object]:
    return {
        "query": query,
        "limit": maximum,
        "tolerance": 0,
        "mode": "auto",
        "threshold": 0,
        "preflight": False,
    }


class VaultForgeAdapter(NativeSearchMcpAdapter):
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
            VAULTFORGE_DESCRIPTOR,
            installation,
            lock,
            workspaces,
            parse_vaultforge_search,
            _search_arguments,
            **({} if client_factory is None else {"client_factory": client_factory}),
            max_results=max_results,
        )
