from __future__ import annotations

from typing import Any

from capability_registry import AdapterRequest, CapabilityAdapter

from .adapter import AdapterStepRequest, MCPAdapter


class MCPExecutorAdapter(CapabilityAdapter):
    """Bridge between executor's generic AdapterRequest and MCPAdapter."""

    def __init__(self, mcp_adapter: MCPAdapter) -> None:
        self._mcp = mcp_adapter

    async def execute(self, request: AdapterRequest) -> dict[str, Any]:
        metadata = dict(request.metadata or {})
        arguments = metadata.get("arguments") or {}
        if not isinstance(arguments, dict):
            arguments = {}
        server_id = metadata.get("server_id")
        tool_name = metadata.get("tool_name")

        step_request = AdapterStepRequest(
            account_id=request.account_id,
            user_id=request.user_id,
            session_id=request.session_id,
            task_id=request.task_id,
            step_id=request.step_id,
            capability_name=request.capability.name,
            arguments=arguments,
            server_id_override=str(server_id) if server_id else None,
            tool_name_override=str(tool_name) if tool_name else None,
            metadata=metadata,
        )
        return await self._mcp.execute(step_request)
