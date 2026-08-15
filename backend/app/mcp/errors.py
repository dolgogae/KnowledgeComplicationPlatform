from __future__ import annotations


class McpError(RuntimeError):
    """Base class for provider-kernel failures safe to record as degradation."""


class LockValidationError(McpError):
    """A process configuration does not match the repository MCP lock."""


class WorkspaceSecurityError(McpError):
    """An isolated workspace or artifact attempted to escape its root."""


class ProviderProtocolError(McpError):
    """A provider emitted invalid or excessive stdio protocol output."""


class ProviderTimeoutError(McpError):
    """A provider exceeded the timeout for an operation."""


class ProviderCrashedError(McpError):
    """A provider exited while serving a request."""


class CircuitOpenError(McpError):
    """A provider is temporarily disabled after repeated failures."""


class ImmutableArtifactError(McpError):
    """A terminal artifact record or version workspace would be overwritten."""
