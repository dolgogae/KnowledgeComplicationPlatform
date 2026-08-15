from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.mcp.errors import ProviderProtocolError
from app.mcp.supervisor import StdioJsonRpcSupervisor
from app.mcp.types import ProviderProcessConfig

MCP_PROTOCOL_VERSION = "2024-11-05"


def _mapping(value: object, operation: str) -> Mapping[str, Any]:
    if not isinstance(value, dict):
        raise ProviderProtocolError(f"native MCP {operation} result must be an object")
    return value


class NativeMcpClient:
    """Small MCP client limited to initialize, tools/list, and tools/call."""

    def __init__(self, config: ProviderProcessConfig) -> None:
        self._config = config
        self._supervisor = StdioJsonRpcSupervisor(config)
        self._initialized = False

    async def initialize(self) -> None:
        if self._initialized:
            return
        result = _mapping(
            await self._supervisor.request(
                "initialize",
                {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "group-brain", "version": "0.1.0"},
                },
                timeout_seconds=self._config.startup_timeout_seconds,
            ),
            "initialize",
        )
        if not isinstance(result.get("protocolVersion"), str) or not isinstance(
            result.get("capabilities"), dict
        ):
            raise ProviderProtocolError("native MCP initialize response is incomplete")
        await self._supervisor.notify("notifications/initialized", {})
        self._initialized = True

    async def list_tools(self) -> tuple[str, ...]:
        await self.initialize()
        result = _mapping(
            await self._supervisor.request(
                "tools/list", {}, timeout_seconds=self._config.startup_timeout_seconds
            ),
            "tools/list",
        )
        raw_tools = result.get("tools")
        if not isinstance(raw_tools, list):
            raise ProviderProtocolError("native MCP tools/list response has no tools")
        names: list[str] = []
        for tool in raw_tools:
            if not isinstance(tool, dict) or not isinstance(tool.get("name"), str):
                raise ProviderProtocolError("native MCP tools/list entry is invalid")
            names.append(tool["name"])
        return tuple(names)

    async def call_tool(
        self,
        name: str,
        arguments: Mapping[str, object],
        *,
        timeout_seconds: float | None = None,
    ) -> Mapping[str, Any]:
        await self.initialize()
        result = _mapping(
            await self._supervisor.request(
                "tools/call",
                {"name": name, "arguments": arguments},
                timeout_seconds=timeout_seconds or self._config.query_timeout_seconds,
            ),
            "tools/call",
        )
        if result.get("isError") is True:
            raise ProviderProtocolError(f"native MCP tool {name} returned an error")
        return result

    async def close(self) -> None:
        self._initialized = False
        await self._supervisor.close()
