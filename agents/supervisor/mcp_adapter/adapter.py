from __future__ import annotations

import asyncio
import json
import random
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from adapter_contract import (
    AdapterContractError,
    ArtifactRef,
    SourceRef,
    build_adapter_error_result,
    build_adapter_result,
    require_adapter_context,
)

from .auth import MCPAuthProvider
from .circuit_breaker import CircuitBreaker
from .discovery import MCPDiscoveryService
from .errors import (
    MCPAdapterError,
    MCPAuthError,
    MCPCircuitOpenError,
    MCPPermissionDeniedError,
    MCPProtocolError,
    MCPRateLimitError,
    MCPTimeoutError,
    MCPToolError,
    MCPTransportError,
)
from .models import (
    MCPCallContext,
    MCPCallResult,
    MCPServerDescriptor,
    MCPToolDescriptor,
)
from .ownership import ServerOwnership
from .registry import MCPServerRegistry
from .transport import AsyncMCPTransport
from .validator import MCPSchemaValidator

ApprovalChecker = Callable[
    [MCPServerDescriptor, MCPToolDescriptor, MCPCallContext],
    Awaitable[bool],
]
AuditSink = Callable[[dict[str, Any]], Awaitable[None]]


@dataclass(frozen=True)
class AdapterStepRequest:
    """Subset of executor AdapterRequest the MCP adapter actually consumes."""

    account_id: str
    user_id: str
    session_id: str
    task_id: str
    step_id: str
    capability_name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    server_id_override: str | None = None
    tool_name_override: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class MCPAdapter:
    registry: MCPServerRegistry
    discovery: MCPDiscoveryService
    auth: MCPAuthProvider
    transports: dict[str, AsyncMCPTransport]
    validator: MCPSchemaValidator = field(default_factory=MCPSchemaValidator)
    breaker: CircuitBreaker = field(default_factory=CircuitBreaker)
    approval_checker: ApprovalChecker | None = None
    audit_sink: AuditSink | None = None
    clock: Callable[[], float] = field(default=time.monotonic)
    _semaphores: dict[tuple[str, str, str], asyncio.Semaphore] = field(default_factory=dict)

    async def prewarm(
        self,
        *,
        account_id: str,
        user_id: str = "",
    ) -> list[tuple[MCPServerDescriptor, MCPToolDescriptor]]:
        """Run discovery for every server visible to (account_id, user_id).

        Returns a flat list of (server, tool) pairs that downstream callers
        (e.g. PlanAgent) can use to populate the capability registry.
        Failures during discovery are swallowed per-server so a single broken
        endpoint never wipes out the rest.
        """
        result: list[tuple[MCPServerDescriptor, MCPToolDescriptor]] = []
        for server in self.registry.visible_to(account_id=account_id, user_id=user_id):
            try:
                tools = await self.discovery.list_tools(server)
            except MCPAdapterError:
                continue
            for tool in tools:
                result.append((server, tool))
        return result

    async def execute(self, request: AdapterStepRequest) -> dict[str, Any]:
        try:
            require_adapter_context(request, adapter_name="mcp")
        except AdapterContractError as exc:
            return build_adapter_error_result(
                message=str(exc),
                error_class="AdapterContractError",
                error_code="adapter_context_invalid",
            )
        ctx = MCPCallContext(
            account_id=request.account_id,
            user_id=request.user_id,
            session_id=request.session_id,
            task_id=request.task_id,
            step_id=request.step_id,
            trace_id=request.metadata.get("trace_id") or uuid.uuid4().hex,
        )

        try:
            server_id, tool_name = self._resolve_target(request)
            server = self.registry.require_access(
                server_id=server_id,
                account_id=ctx.account_id,
                user_id=ctx.user_id,
            )
            tool = await self._resolve_tool(server, tool_name)

            self._enforce_user_local_policy(server, tool)
            await self._maybe_require_approval(server, tool, ctx)

            self.validator.validate_arguments(
                tool_name=tool.qualified_name,
                schema=tool.input_schema,
                arguments=request.arguments,
            )

            call_result = await self._call_with_retries(
                server=server,
                tool=tool,
                ctx=ctx,
                arguments=request.arguments,
            )
            return await self._finalize(server, tool, ctx, call_result, request)
        except MCPAdapterError as exc:
            await self._audit(
                server_id=request.server_id_override or request.capability_name,
                tool=request.tool_name_override or "",
                ctx=ctx,
                status="failed",
                error=exc,
            )
            return self._normalize_error(exc)

    def _resolve_target(self, request: AdapterStepRequest) -> tuple[str, str]:
        if request.server_id_override and request.tool_name_override:
            return request.server_id_override, request.tool_name_override
        if "." not in request.capability_name:
            raise MCPProtocolError(
                f"capability_name {request.capability_name!r} is not in " "'<server_id>.<tool_name>' form"
            )
        server_id, _, tool_name = request.capability_name.partition(".")
        if not server_id or not tool_name:
            raise MCPProtocolError(f"capability_name {request.capability_name!r} missing server or tool")
        return server_id, tool_name

    async def _resolve_tool(self, server: MCPServerDescriptor, tool_name: str) -> MCPToolDescriptor:
        tools = await self.discovery.list_tools(server)
        for tool in tools:
            if tool.name == tool_name:
                return tool
        raise MCPProtocolError(
            f"tool {tool_name!r} not found on server {server.server_id!r}",
            details={"server_id": server.server_id, "tool": tool_name},
        )

    def _enforce_user_local_policy(self, server: MCPServerDescriptor, tool: MCPToolDescriptor) -> None:
        if server.ownership != ServerOwnership.USER_LOCAL:
            return
        policy = server.user_local_policy
        if tool.name in policy.blocked_tool_names:
            raise MCPPermissionDeniedError(
                f"tool {tool.qualified_name!r} blocked by user-local policy",
            )
        if tool.destructive and policy.block_destructive:
            raise MCPPermissionDeniedError(
                f"destructive tool {tool.qualified_name!r} blocked by user-local policy",
            )
        if not policy.transport_allowed(server.transport):
            raise MCPPermissionDeniedError(
                f"transport {server.transport!r} disallowed for user-local servers",
            )
        if server.auth.propagate_user_identity and not policy.allow_propagate_user_identity:
            raise MCPPermissionDeniedError(
                "user-local server cannot propagate identity headers",
            )

    async def _maybe_require_approval(
        self,
        server: MCPServerDescriptor,
        tool: MCPToolDescriptor,
        ctx: MCPCallContext,
    ) -> None:
        if not tool.destructive:
            return
        need_user_confirmation = (
            server.ownership == ServerOwnership.USER_LOCAL
            and server.user_local_policy.require_user_confirmation_for_destructive
        )
        if not need_user_confirmation:
            return
        if self.approval_checker is None:
            raise MCPPermissionDeniedError(
                f"destructive tool {tool.qualified_name!r} requires approval but no checker is configured",
            )
        approved = await self.approval_checker(server, tool, ctx)
        if not approved:
            raise MCPPermissionDeniedError(
                f"user approval rejected for destructive tool {tool.qualified_name!r}",
            )

    async def _call_with_retries(
        self,
        *,
        server: MCPServerDescriptor,
        tool: MCPToolDescriptor,
        ctx: MCPCallContext,
        arguments: dict[str, Any],
    ) -> MCPCallResult:
        transport = self.transports.get(server.transport)
        if transport is None:
            raise MCPTransportError(
                f"no transport registered for {server.transport!r}",
                details={"server_id": server.server_id},
            )

        max_attempts = 1 + max(0, server.max_retries)
        if not tool.idempotent:
            max_attempts = 1

        attempt = 0
        last_exc: MCPAdapterError | None = None
        started = self.clock()
        while attempt < max_attempts:
            attempt += 1
            try:
                self.breaker.before_call(ctx.account_id, server.server_id)
            except MCPCircuitOpenError:
                raise

            try:
                headers = await self.auth.headers_for(server, ctx)
            except MCPAuthError:
                self.breaker.on_failure(ctx.account_id, server.server_id)
                raise

            try:
                async with self._concurrency_slot(server, ctx):
                    response = await transport.call_tool(
                        server,
                        tool.name,
                        arguments,
                        headers=headers,
                        timeout=server.call_timeout_seconds,
                    )
            except asyncio.TimeoutError as exc:
                self.breaker.on_failure(ctx.account_id, server.server_id)
                last_exc = MCPTimeoutError(
                    f"tool {tool.qualified_name!r} timed out after " f"{server.call_timeout_seconds}s",
                    details={"attempt": attempt},
                )
                if not self._should_retry(tool, attempt, max_attempts):
                    raise last_exc from exc
            except MCPRateLimitError as exc:
                self.breaker.on_failure(ctx.account_id, server.server_id)
                last_exc = exc
                if not self._should_retry(tool, attempt, max_attempts):
                    raise
            except MCPTransportError as exc:
                self.breaker.on_failure(ctx.account_id, server.server_id)
                last_exc = exc
                if not self._should_retry(tool, attempt, max_attempts):
                    raise
            except MCPProtocolError as exc:
                self.breaker.on_failure(ctx.account_id, server.server_id)
                raise exc
            else:
                if response.is_error:
                    self.breaker.on_failure(ctx.account_id, server.server_id)
                    raise MCPToolError(
                        response.error_message or "tool reported error",
                        details={"code": response.error_code, "content": response.content},
                    )
                self.breaker.on_success(ctx.account_id, server.server_id)
                duration_ms = int((self.clock() - started) * 1000)
                return MCPCallResult(
                    state="completed",
                    content=response.content,
                    is_error=False,
                    attempt=attempt,
                    duration_ms=duration_ms,
                )

            await asyncio.sleep(self._backoff(server.retry_backoff_seconds, attempt))

        if last_exc is not None:
            raise last_exc
        raise MCPProtocolError("MCP call exhausted attempts without producing a result")

    def _should_retry(self, tool: MCPToolDescriptor, attempt: int, max_attempts: int) -> bool:
        if not tool.idempotent:
            return False
        return attempt < max_attempts

    def _backoff(self, base: float, attempt: int) -> float:
        capped = min(base * (2 ** (attempt - 1)), 8.0)
        return capped + random.uniform(0, base)

    def _concurrency_slot(self, server: MCPServerDescriptor, ctx: MCPCallContext) -> Any:
        if server.ownership != ServerOwnership.USER_LOCAL:
            return _NullSlot()
        key = (ctx.account_id, ctx.user_id, server.server_id)
        sem = self._semaphores.get(key)
        if sem is None:
            limit = max(1, server.user_local_policy.max_concurrent_calls)
            sem = asyncio.Semaphore(limit)
            self._semaphores[key] = sem
        return sem

    async def _finalize(
        self,
        server: MCPServerDescriptor,
        tool: MCPToolDescriptor,
        ctx: MCPCallContext,
        result: MCPCallResult,
        request: AdapterStepRequest,
    ) -> dict[str, Any]:
        text_chunks: list[str] = []
        for part in result.content:
            if not isinstance(part, dict):
                continue
            if part.get("type") == "text" and isinstance(part.get("text"), str):
                text_chunks.append(part["text"].strip())
        rendered = "\n\n".join(text_chunks) or json.dumps(result.content, ensure_ascii=False)
        await self._audit(
            server_id=server.server_id,
            tool=tool.name,
            ctx=ctx,
            status="completed",
            duration_ms=result.duration_ms,
            attempt=result.attempt,
        )
        artifact_id = f"mcp::{server.server_id}::{ctx.trace_id}"
        return build_adapter_result(
            state=result.state,
            result=rendered,
            artifact_id=artifact_id,
            sources=[
                SourceRef(
                    source_id=f"{server.server_id}.{tool.name}",
                    source_type="mcp_tool",
                    title=tool.qualified_name,
                    uri=server.endpoint,
                    account_id=ctx.account_id,
                    user_id=ctx.user_id,
                    metadata={"ownership": server.ownership.value},
                )
            ],
            artifacts=[
                ArtifactRef(
                    artifact_id=artifact_id,
                    kind="mcp_content",
                    name=f"{tool.name}.json",
                    source_id=f"{server.server_id}.{tool.name}",
                    metadata={
                        "content_part_count": len(result.content),
                        "content_types": [
                            str(part.get("type") or "unknown") for part in result.content if isinstance(part, dict)
                        ],
                    },
                )
            ],
            metadata={
                "server_id": server.server_id,
                "tool": tool.name,
                "attempt": result.attempt,
                "duration_ms": result.duration_ms,
                "ownership": server.ownership.value,
                "trace_id": ctx.trace_id,
            },
        )

    def _normalize_error(self, exc: MCPAdapterError) -> dict[str, Any]:
        return build_adapter_error_result(
            message=exc.message,
            error_class=exc.__class__.__name__,
            error_code=exc.code,
            details=exc.details,
        )

    async def _audit(
        self,
        *,
        server_id: str,
        tool: str,
        ctx: MCPCallContext,
        status: str,
        duration_ms: int = 0,
        attempt: int = 0,
        error: MCPAdapterError | None = None,
    ) -> None:
        if self.audit_sink is None:
            return
        payload = {
            "event": "mcp.call",
            "server_id": server_id,
            "tool": tool,
            "status": status,
            "account_id": ctx.account_id,
            "user_id": ctx.user_id,
            "session_id": ctx.session_id,
            "task_id": ctx.task_id,
            "step_id": ctx.step_id,
            "trace_id": ctx.trace_id,
            "duration_ms": duration_ms,
            "attempt": attempt,
        }
        if error is not None:
            payload["error_class"] = error.__class__.__name__
            payload["error_code"] = error.code
        try:
            await self.audit_sink(payload)
        except Exception:  # pragma: no cover - audit is best-effort
            pass


class _NullSlot:
    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False
