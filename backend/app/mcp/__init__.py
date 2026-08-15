"""Isolated stdio MCP provider kernel.

Concrete provider adapters live outside this package.  The kernel deliberately
exposes only the common, engine-neutral contract used by compilation and
retrieval.
"""

from app.mcp.adapter import StdioMcpAdapter
from app.mcp.kernel import McpProviderKernel
from app.mcp.types import (
    ArtifactReference,
    BuildSummary,
    NormalizedSearchResult,
    ProviderCapabilities,
    ProviderHealth,
    ProviderProcessConfig,
    SearchSummary,
)

__all__ = [
    "ArtifactReference",
    "BuildSummary",
    "McpProviderKernel",
    "NormalizedSearchResult",
    "ProviderCapabilities",
    "ProviderHealth",
    "ProviderProcessConfig",
    "SearchSummary",
    "StdioMcpAdapter",
]
