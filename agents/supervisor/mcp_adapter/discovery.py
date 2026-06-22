from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Iterable

from .errors import MCPDiscoveryError
from .models import MCPServerDescriptor, MCPToolDescriptor
from .transport import AsyncMCPTransport


@dataclass
class _CacheEntry:
    fetched_at: float
    tools: list[MCPToolDescriptor]


@dataclass
class MCPDiscoveryService:
    transports: dict[str, AsyncMCPTransport]
    clock: Callable[[], float] = field(default=time.monotonic)
    _cache: dict[str, _CacheEntry] = field(default_factory=dict)
    _locks: dict[str, asyncio.Lock] = field(default_factory=dict)

    def _transport_for(self, server: MCPServerDescriptor) -> AsyncMCPTransport:
        transport = self.transports.get(server.transport)
        if transport is None:
            raise MCPDiscoveryError(
                f"transport {server.transport!r} not registered",
                details={"server_id": server.server_id},
            )
        return transport

    def _filter_tools(
        self,
        server: MCPServerDescriptor,
        raw_tools: Iterable[dict],
    ) -> list[MCPToolDescriptor]:
        allow = set(server.allow_tools or [])
        deny = set(server.deny_tools or [])
        blocked_by_policy = set()
        if server.is_user_local():
            blocked_by_policy.update(server.user_local_policy.blocked_tool_names)

        results: list[MCPToolDescriptor] = []
        for raw in raw_tools:
            name = str(raw.get("name", "")).strip()
            if not name:
                continue
            if name in deny or name in blocked_by_policy:
                continue
            if allow and name not in allow:
                continue
            input_schema = raw.get("inputSchema") or {}
            if not isinstance(input_schema, dict):
                continue
            results.append(
                MCPToolDescriptor(
                    server_id=server.server_id,
                    name=name,
                    qualified_name=f"{server.server_id}.{name}",
                    title=str(raw.get("title") or name),
                    description=str(raw.get("description") or ""),
                    input_schema=input_schema,
                    output_schema=raw.get("outputSchema"),
                    annotations=dict(raw.get("annotations") or {}),
                    discovered_at=datetime.now(timezone.utc),
                )
            )
        return results

    async def list_tools(
        self,
        server: MCPServerDescriptor,
        *,
        force_refresh: bool = False,
    ) -> list[MCPToolDescriptor]:
        lock = self._locks.setdefault(server.server_id, asyncio.Lock())
        async with lock:
            cached = self._cache.get(server.server_id)
            now = self.clock()
            if not force_refresh and cached is not None and (now - cached.fetched_at) < server.discovery_ttl_seconds:
                return list(cached.tools)

            transport = self._transport_for(server)
            try:
                raw = await transport.list_tools(server)
            except Exception as exc:
                if cached is not None:
                    return list(cached.tools)
                raise MCPDiscoveryError(
                    f"discovery failed for {server.server_id!r}: {exc}",
                    details={"server_id": server.server_id},
                ) from exc

            tools = self._filter_tools(server, raw)
            self._cache[server.server_id] = _CacheEntry(fetched_at=now, tools=list(tools))
            return list(tools)

    def invalidate(self, server_id: str) -> None:
        self._cache.pop(server_id, None)

    def cached(self, server_id: str) -> list[MCPToolDescriptor]:
        entry = self._cache.get(server_id)
        return [] if entry is None else list(entry.tools)
