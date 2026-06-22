from __future__ import annotations

from typing import Iterable

from .errors import MCPPermissionDeniedError
from .models import MCPServerDescriptor
from .ownership import ServerOwnership


class MCPServerRegistry:
    """Tenant and ownership aware registry for MCP server descriptors.

    Visibility rules:
      * enterprise servers: visible to any user under their declared account
        (or any account when account_id="*").
      * user_local servers: only visible to the owner (account_id, user_id).
    """

    def __init__(
        self,
        descriptors: Iterable[MCPServerDescriptor] | None = None,
    ) -> None:
        self._by_id: dict[str, MCPServerDescriptor] = {}
        for descriptor in descriptors or []:
            self.register(descriptor)

    def register(self, descriptor: MCPServerDescriptor) -> None:
        if not descriptor.server_id:
            raise ValueError("server_id is required")
        if descriptor.ownership == ServerOwnership.USER_LOCAL:
            if not descriptor.owner_user_id:
                raise ValueError(f"user_local server {descriptor.server_id!r} requires owner_user_id")
            if not descriptor.account_id or descriptor.account_id == "*":
                raise ValueError(f"user_local server {descriptor.server_id!r} requires explicit account_id")
            if not descriptor.user_local_policy.transport_allowed(descriptor.transport):
                raise ValueError(
                    "user_local server transport " f"{descriptor.transport!r} not in policy.allowed_transports"
                )
        self._by_id[descriptor.server_id] = descriptor

    def remove(self, server_id: str) -> None:
        self._by_id.pop(server_id, None)

    def get(self, server_id: str) -> MCPServerDescriptor | None:
        return self._by_id.get(server_id)

    def list_all(self) -> list[MCPServerDescriptor]:
        return list(self._by_id.values())

    def visible_to(
        self,
        *,
        account_id: str,
        user_id: str = "",
    ) -> list[MCPServerDescriptor]:
        visible: list[MCPServerDescriptor] = []
        for descriptor in self._by_id.values():
            if descriptor.ownership == ServerOwnership.ENTERPRISE:
                if descriptor.account_id in (account_id, "*"):
                    visible.append(descriptor)
            else:
                if descriptor.account_id == account_id and descriptor.owner_user_id == user_id:
                    visible.append(descriptor)
        return visible

    def require_access(
        self,
        *,
        server_id: str,
        account_id: str,
        user_id: str,
    ) -> MCPServerDescriptor:
        descriptor = self._by_id.get(server_id)
        if descriptor is None:
            raise MCPPermissionDeniedError(
                f"server {server_id!r} not registered",
                details={"account_id": account_id, "user_id": user_id},
            )
        if descriptor.ownership == ServerOwnership.ENTERPRISE:
            if descriptor.account_id not in (account_id, "*"):
                raise MCPPermissionDeniedError(
                    f"enterprise server {server_id!r} not bound to account {account_id!r}",
                    details={
                        "account_id": account_id,
                        "user_id": user_id,
                        "server_id": server_id,
                    },
                )
            return descriptor
        # user_local
        if descriptor.account_id != account_id or descriptor.owner_user_id != user_id:
            raise MCPPermissionDeniedError(
                f"user_local server {server_id!r} only accessible to its owner",
                details={
                    "account_id": account_id,
                    "user_id": user_id,
                    "server_id": server_id,
                },
            )
        return descriptor
