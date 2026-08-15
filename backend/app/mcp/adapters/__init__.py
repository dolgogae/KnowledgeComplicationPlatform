"""Verified concrete MCP search adapters."""

from app.mcp.adapters.mcpvault import MCPVAULT_DESCRIPTOR, McpVaultAdapter
from app.mcp.adapters.native_search import ProviderInstallation
from app.mcp.adapters.vaultforge import VAULTFORGE_DESCRIPTOR, VaultForgeAdapter

__all__ = [
    "MCPVAULT_DESCRIPTOR",
    "VAULTFORGE_DESCRIPTOR",
    "McpVaultAdapter",
    "ProviderInstallation",
    "VaultForgeAdapter",
]
