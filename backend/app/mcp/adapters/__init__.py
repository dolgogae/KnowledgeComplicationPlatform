"""Verified concrete MCP search adapters."""

from app.mcp.adapters.arrowhead import (
    ARROWHEAD_DESCRIPTOR,
    ArrowheadAdapter,
    ArrowheadDaemonConfig,
)
from app.mcp.adapters.descriptors import ARROWHEAD, OBSIDIAN_MCP
from app.mcp.adapters.mcpvault import MCPVAULT_DESCRIPTOR, McpVaultAdapter
from app.mcp.adapters.native_search import ProviderInstallation
from app.mcp.adapters.obsidian_mcp import OBSIDIAN_DESCRIPTOR, ObsidianMcpAdapter
from app.mcp.adapters.vaultforge import VAULTFORGE_DESCRIPTOR, VaultForgeAdapter

__all__ = [
    "ARROWHEAD",
    "ARROWHEAD_DESCRIPTOR",
    "MCPVAULT_DESCRIPTOR",
    "OBSIDIAN_DESCRIPTOR",
    "OBSIDIAN_MCP",
    "VAULTFORGE_DESCRIPTOR",
    "ArrowheadAdapter",
    "ArrowheadDaemonConfig",
    "McpVaultAdapter",
    "ObsidianMcpAdapter",
    "ProviderInstallation",
    "VaultForgeAdapter",
]
