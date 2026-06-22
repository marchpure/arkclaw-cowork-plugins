from __future__ import annotations


class MCPAdapterError(Exception):
    code: str = "mcp_error"
    http_status: int | None = None

    def __init__(self, message: str, *, details: dict | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = dict(details or {})


class MCPDiscoveryError(MCPAdapterError):
    code = "mcp_discovery_failed"


class MCPInputValidationError(MCPAdapterError):
    code = "mcp_invalid_input"


class MCPAuthError(MCPAdapterError):
    code = "mcp_auth_failed"
    http_status = 401


class MCPRateLimitError(MCPAdapterError):
    code = "mcp_rate_limited"
    http_status = 429


class MCPTimeoutError(MCPAdapterError):
    code = "mcp_timeout"


class MCPCircuitOpenError(MCPAdapterError):
    code = "mcp_circuit_open"


class MCPProtocolError(MCPAdapterError):
    code = "mcp_protocol_error"


class MCPToolError(MCPAdapterError):
    code = "mcp_tool_error"


class MCPTransportError(MCPAdapterError):
    code = "mcp_transport_error"


class MCPPermissionDeniedError(MCPAdapterError):
    code = "mcp_permission_denied"
    http_status = 403
