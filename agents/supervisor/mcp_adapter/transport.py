from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Protocol

from .errors import MCPProtocolError, MCPTransportError
from .models import MCPServerDescriptor


@dataclass(frozen=True)
class MCPInvokeResponse:
    content: list[dict[str, Any]]
    is_error: bool = False
    error_code: str = ""
    error_message: str = ""
    structured: dict[str, Any] | None = None


class AsyncMCPTransport(Protocol):
    async def list_tools(
        self,
        server: MCPServerDescriptor,
        *,
        headers: dict[str, str] | None = None,
    ) -> list[dict[str, Any]]: ...

    async def call_tool(
        self,
        server: MCPServerDescriptor,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> MCPInvokeResponse: ...

    async def aclose(self) -> None: ...


ToolHandler = Callable[[dict[str, Any]], Awaitable[MCPInvokeResponse]]


@dataclass
class InProcessTool:
    name: str
    title: str
    description: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any] | None
    annotations: dict[str, Any]
    handler: ToolHandler


class InProcessMCPTransport:
    """A transport that runs tools as awaitables inside the same process.

    Useful for:
      * unit tests of the MCP adapter pipeline;
      * registering trusted enterprise capabilities that have no remote endpoint;
      * sandboxed user-local plugins that supervisor decides to run in-process.
    """

    def __init__(self) -> None:
        self._servers: dict[str, dict[str, InProcessTool]] = {}

    def register_tool(self, server_id: str, tool: InProcessTool) -> None:
        bucket = self._servers.setdefault(server_id, {})
        bucket[tool.name] = tool

    def remove_server(self, server_id: str) -> None:
        self._servers.pop(server_id, None)

    async def list_tools(
        self,
        server: MCPServerDescriptor,
        *,
        headers: dict[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        bucket = self._servers.get(server.server_id)
        if bucket is None:
            raise MCPProtocolError(f"server {server.server_id!r} not registered")
        return [
            {
                "name": tool.name,
                "title": tool.title,
                "description": tool.description,
                "inputSchema": tool.input_schema,
                "outputSchema": tool.output_schema,
                "annotations": tool.annotations,
            }
            for tool in bucket.values()
        ]

    async def call_tool(
        self,
        server: MCPServerDescriptor,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> MCPInvokeResponse:
        bucket = self._servers.get(server.server_id) or {}
        tool = bucket.get(tool_name)
        if tool is None:
            raise MCPProtocolError(f"tool {tool_name!r} not registered for {server.server_id!r}")
        try:
            if timeout is not None:
                return await asyncio.wait_for(tool.handler(arguments), timeout=timeout)
            return await tool.handler(arguments)
        except asyncio.TimeoutError:
            raise
        except MCPTransportError:
            raise
        except Exception as exc:
            raise MCPTransportError(
                f"in-process tool {tool_name!r} raised: {exc}",
                details={"server_id": server.server_id, "tool": tool_name},
            ) from exc

    async def aclose(self) -> None:
        self._servers.clear()
