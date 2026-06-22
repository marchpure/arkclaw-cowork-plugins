from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class ServerOwnership(str, Enum):
    """Who owns the MCP server lifecycle and policy."""

    ENTERPRISE = "enterprise"
    """Centrally registered by the tenant administrator. Trusted by default."""

    USER_LOCAL = "user_local"
    """Provided by an individual user (personal stdio launcher, BYO MCP, etc.).

    Treated as untrusted: per-user scoping, default-deny destructive tools,
    egress firewall and explicit approval requirements.
    """


@dataclass(frozen=True)
class UserLocalPolicy:
    """Hard constraints for user-supplied MCP servers."""

    require_user_confirmation_for_destructive: bool = True
    block_destructive: bool = False
    allow_propagate_user_identity: bool = False
    forbid_enterprise_tool_names: bool = True
    max_concurrent_calls: int = 2
    allowed_transports: tuple[str, ...] = ("in_process", "stdio")
    allowed_egress_hosts: tuple[str, ...] = ()
    require_approval_decorator: bool = True
    blocked_tool_names: tuple[str, ...] = field(default=())

    def transport_allowed(self, transport: str) -> bool:
        return transport in self.allowed_transports

    def egress_allowed(self, host: str) -> bool:
        if not self.allowed_egress_hosts:
            return False
        return host.lower() in {item.lower() for item in self.allowed_egress_hosts}


DEFAULT_USER_LOCAL_POLICY = UserLocalPolicy()
