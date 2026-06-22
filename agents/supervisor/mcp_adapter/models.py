from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .ownership import DEFAULT_USER_LOCAL_POLICY, ServerOwnership, UserLocalPolicy


@dataclass(frozen=True)
class OAuth2ClientCredentials:
    token_url: str
    client_id_ref: str
    client_secret_ref: str
    scope: str = ""
    audience: str = ""


@dataclass(frozen=True)
class MTLSConfig:
    cert_ref: str
    key_ref: str
    ca_ref: str = ""


@dataclass(frozen=True)
class MCPAuthConfig:
    mode: str = "none"
    bearer_token_ref: str = ""
    api_key_ref: str = ""
    header_name: str = "Authorization"
    oauth2: OAuth2ClientCredentials | None = None
    mtls: MTLSConfig | None = None
    propagate_user_identity: bool = False

    def __repr__(self) -> str:  # avoid leaking refs in logs
        return f"MCPAuthConfig(mode={self.mode!r})"


@dataclass(frozen=True)
class CircuitBreakerConfig:
    failure_threshold: int = 5
    recovery_seconds: float = 30.0
    half_open_max_calls: int = 1


@dataclass(frozen=True)
class MCPServerDescriptor:
    server_id: str
    account_id: str = "*"
    ownership: ServerOwnership = ServerOwnership.ENTERPRISE
    owner_user_id: str = ""
    transport: str = "in_process"
    endpoint: str = ""
    launch_argv: list[str] | None = None
    auth: MCPAuthConfig = field(default_factory=MCPAuthConfig)
    discovery_ttl_seconds: int = 300
    call_timeout_seconds: float = 30.0
    max_retries: int = 1
    retry_backoff_seconds: float = 0.2
    circuit_breaker: CircuitBreakerConfig = field(
        default_factory=CircuitBreakerConfig,
    )
    allow_tools: list[str] | None = None
    deny_tools: list[str] | None = None
    user_local_policy: UserLocalPolicy = field(
        default_factory=lambda: DEFAULT_USER_LOCAL_POLICY,
    )
    metadata: dict[str, Any] = field(default_factory=dict)

    def is_user_local(self) -> bool:
        return self.ownership == ServerOwnership.USER_LOCAL

    def is_enterprise(self) -> bool:
        return self.ownership == ServerOwnership.ENTERPRISE


@dataclass(frozen=True)
class MCPToolDescriptor:
    server_id: str
    name: str
    qualified_name: str
    title: str
    description: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any] | None
    annotations: dict[str, Any] = field(default_factory=dict)
    discovered_at: datetime | None = None

    @property
    def idempotent(self) -> bool:
        return bool(self.annotations.get("idempotentHint", False))

    @property
    def destructive(self) -> bool:
        return bool(self.annotations.get("destructiveHint", False))


@dataclass(frozen=True)
class MCPCallContext:
    account_id: str
    user_id: str
    session_id: str
    task_id: str
    step_id: str
    trace_id: str


@dataclass(frozen=True)
class MCPCallResult:
    state: str
    content: list[dict[str, Any]]
    is_error: bool = False
    error_code: str = ""
    error_message: str = ""
    attempt: int = 1
    duration_ms: int = 0
