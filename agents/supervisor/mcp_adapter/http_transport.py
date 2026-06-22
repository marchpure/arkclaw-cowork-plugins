from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import dataclass
from typing import Any

import httpx

from .errors import (
    MCPAuthError,
    MCPProtocolError,
    MCPRateLimitError,
    MCPTransportError,
)
from .models import MCPServerDescriptor
from .transport import MCPInvokeResponse


@dataclass
class HttpMCPTransport:
    """JSON-RPC 2.0 over HTTP / Streamable HTTP transport.

    Each call opens a short-lived `httpx.AsyncClient` with the server's
    `endpoint` as the base URL and uses POST <endpoint> for the JSON-RPC
    request. This keeps the transport stateless and avoids per-tenant
    socket reuse problems.
    """

    protocol_version: str = "2025-03-26"
    user_agent: str = "arkclaw-supervisor/mcp-http"
    _client_factory: Any = None

    def _build_client(self, server: MCPServerDescriptor) -> httpx.AsyncClient:
        if self._client_factory is not None:
            return self._client_factory(server)
        return httpx.AsyncClient(
            base_url=server.endpoint,
            timeout=httpx.Timeout(server.call_timeout_seconds),
        )

    async def _rpc(
        self,
        server: MCPServerDescriptor,
        method: str,
        params: dict[str, Any] | None,
        *,
        headers: dict[str, str] | None,
        timeout: float | None,
    ) -> dict[str, Any]:
        body = {
            "jsonrpc": "2.0",
            "id": uuid.uuid4().hex,
            "method": method,
            "params": params or {},
        }
        merged_headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": self.user_agent,
            "MCP-Protocol-Version": self.protocol_version,
        }
        if headers:
            merged_headers.update(headers)

        request_timeout = timeout if timeout is not None else server.call_timeout_seconds
        client = self._build_client(server)
        try:
            try:
                response = await asyncio.wait_for(
                    client.post("", json=body, headers=merged_headers),
                    timeout=request_timeout,
                )
            except asyncio.TimeoutError:
                raise
            except httpx.HTTPError as exc:
                raise MCPTransportError(
                    f"http transport error: {exc}",
                    details={"server_id": server.server_id, "method": method},
                ) from exc
        finally:
            await client.aclose()

        status = response.status_code
        if status == 401 or status == 403:
            raise MCPAuthError(
                f"mcp server rejected credentials (status={status})",
                details={"server_id": server.server_id, "status": status},
            )
        if status == 429:
            retry_after = response.headers.get("Retry-After") or ""
            raise MCPRateLimitError(
                "rate limited by mcp server",
                details={"server_id": server.server_id, "retry_after": retry_after},
            )
        if status >= 500:
            raise MCPTransportError(
                f"mcp server returned {status}",
                details={"server_id": server.server_id, "status": status, "body": response.text[:512]},
            )
        if status >= 400:
            raise MCPProtocolError(
                f"mcp server returned {status}",
                details={"server_id": server.server_id, "status": status, "body": response.text[:512]},
            )

        try:
            payload = response.json()
        except json.JSONDecodeError as exc:
            raise MCPProtocolError(
                "mcp server returned non-JSON body",
                details={"server_id": server.server_id, "snippet": response.text[:256]},
            ) from exc

        if not isinstance(payload, dict):
            raise MCPProtocolError(
                "json-rpc response must be an object",
                details={"server_id": server.server_id},
            )

        if "error" in payload and payload["error"]:
            error = payload["error"] if isinstance(payload["error"], dict) else {"message": str(payload["error"])}
            raise MCPProtocolError(
                str(error.get("message") or "json-rpc error"),
                details={
                    "server_id": server.server_id,
                    "code": error.get("code"),
                    "data": error.get("data"),
                },
            )

        result = payload.get("result")
        if not isinstance(result, dict):
            raise MCPProtocolError(
                "json-rpc result must be an object",
                details={"server_id": server.server_id},
            )
        return result

    async def list_tools(
        self,
        server: MCPServerDescriptor,
        *,
        headers: dict[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        result = await self._rpc(
            server,
            "tools/list",
            params=None,
            headers=headers,
            timeout=server.call_timeout_seconds,
        )
        tools = result.get("tools")
        if not isinstance(tools, list):
            raise MCPProtocolError(
                "tools/list result missing 'tools' array",
                details={"server_id": server.server_id},
            )
        return [tool for tool in tools if isinstance(tool, dict)]

    async def call_tool(
        self,
        server: MCPServerDescriptor,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> MCPInvokeResponse:
        result = await self._rpc(
            server,
            "tools/call",
            params={"name": tool_name, "arguments": arguments},
            headers=headers,
            timeout=timeout,
        )
        content = result.get("content")
        if not isinstance(content, list):
            content = []
        is_error = bool(result.get("isError", False))
        error_message = ""
        error_code = ""
        if is_error:
            for part in content:
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    error_message = part["text"]
                    break
            error_code = str(result.get("errorCode") or "tool_error")
        return MCPInvokeResponse(
            content=[part for part in content if isinstance(part, dict)],
            is_error=is_error,
            error_code=error_code,
            error_message=error_message,
            structured=result.get("structuredContent") if isinstance(result.get("structuredContent"), dict) else None,
        )

    async def aclose(self) -> None:
        return None
