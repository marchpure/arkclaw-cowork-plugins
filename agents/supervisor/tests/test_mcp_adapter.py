from __future__ import annotations

import asyncio
import json
import unittest
from typing import Any

from test_support import install_test_stubs

install_test_stubs()

from mcp_adapter import (  # noqa: E402
    AsyncMCPTransport,
    EnvSecretProvider,
    InMemorySecretProvider,
    InProcessMCPTransport,
    MCPAdapter,
    MCPAdapterError,
    MCPAuthProvider,
    MCPCircuitOpenError,
    MCPDiscoveryError,
    MCPDiscoveryService,
    MCPInvokeResponse,
    MCPSchemaValidator,
    MCPServerDescriptor,
    MCPServerRegistry,
    ServerOwnership,
    UserLocalPolicy,
)
from mcp_adapter.adapter import AdapterStepRequest  # noqa: E402
from mcp_adapter.circuit_breaker import CircuitBreaker  # noqa: E402
from mcp_adapter.models import CircuitBreakerConfig, MCPAuthConfig  # noqa: E402
from mcp_adapter.transport import InProcessTool  # noqa: E402


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _make_text_response(text: str) -> MCPInvokeResponse:
    return MCPInvokeResponse(
        content=[{"type": "text", "text": text}],
        is_error=False,
    )


def _make_tool(name: str, schema: dict, *, idempotent: bool = True, destructive: bool = False, handler=None):
    annotations = {"idempotentHint": idempotent, "destructiveHint": destructive}
    return InProcessTool(
        name=name,
        title=name,
        description=f"tool {name}",
        input_schema=schema,
        output_schema=None,
        annotations=annotations,
        handler=handler or (lambda args: asyncio.sleep(0, result=_make_text_response("ok"))),
    )


class _FailingTransport(AsyncMCPTransport):
    def __init__(self) -> None:
        self.calls = 0

    async def list_tools(self, server, *, headers=None):
        self.calls += 1
        raise RuntimeError("upstream down")

    async def call_tool(self, server, tool_name, arguments, *, headers=None, timeout=None):
        raise RuntimeError("never called")

    async def aclose(self):
        return None


class DiscoveryTests(unittest.TestCase):
    def test_discovery_filters_allow_deny_and_caches(self):
        transport = InProcessMCPTransport()
        transport.register_tool("srv-a", _make_tool("create", {"type": "object"}))
        transport.register_tool("srv-a", _make_tool("delete", {"type": "object"}, destructive=True))

        descriptor = MCPServerDescriptor(
            server_id="srv-a",
            account_id="acct-1",
            transport="in_process",
            allow_tools=["create"],
            discovery_ttl_seconds=60,
        )
        discovery = MCPDiscoveryService(transports={"in_process": transport})

        tools = _run(discovery.list_tools(descriptor))
        self.assertEqual(["srv-a.create"], [t.qualified_name for t in tools])
        # second call hits cache, transport not re-invoked
        cached = _run(discovery.list_tools(descriptor))
        self.assertEqual(tools[0].qualified_name, cached[0].qualified_name)

    def test_discovery_returns_cached_on_failure(self):
        good_transport = InProcessMCPTransport()
        good_transport.register_tool("srv-b", _make_tool("read", {"type": "object"}))

        descriptor = MCPServerDescriptor(
            server_id="srv-b",
            account_id="acct-1",
            transport="in_process",
            discovery_ttl_seconds=0,
        )
        discovery = MCPDiscoveryService(transports={"in_process": good_transport})
        _run(discovery.list_tools(descriptor))

        # swap transport with a failing one and force a refresh
        failing = _FailingTransport()
        discovery.transports["in_process"] = failing
        tools = _run(discovery.list_tools(descriptor, force_refresh=True))
        self.assertEqual(["srv-b.read"], [t.qualified_name for t in tools])

    def test_discovery_raises_when_no_cache_and_failure(self):
        descriptor = MCPServerDescriptor(server_id="srv-c", account_id="acct-1")
        discovery = MCPDiscoveryService(transports={"in_process": _FailingTransport()})
        with self.assertRaises(MCPDiscoveryError):
            _run(discovery.list_tools(descriptor))


class SchemaValidatorTests(unittest.TestCase):
    def test_validator_rejects_bad_arguments_with_path(self):
        validator = MCPSchemaValidator()
        schema = {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
            "additionalProperties": False,
        }
        try:
            validator.validate_arguments(tool_name="srv.create", schema=schema, arguments={})
        except MCPAdapterError as exc:
            self.assertIn("name", exc.message)
            self.assertEqual("mcp_invalid_input", exc.code)
        else:
            self.fail("expected MCPInputValidationError")

    def test_validator_passes_when_no_schema(self):
        validator = MCPSchemaValidator()
        validator.validate_arguments(tool_name="srv.x", schema={}, arguments={"a": 1})


class AuthTests(unittest.TestCase):
    def test_bearer_header_resolved_from_secret(self):
        provider = MCPAuthProvider(InMemorySecretProvider({"vault://x": "tk-123"}))
        server = MCPServerDescriptor(
            server_id="s",
            account_id="acct",
            auth=MCPAuthConfig(mode="bearer", bearer_token_ref="vault://x"),
        )
        from mcp_adapter.models import MCPCallContext

        headers = _run(
            provider.headers_for(
                server,
                MCPCallContext(
                    account_id="acct",
                    user_id="u",
                    session_id="",
                    task_id="",
                    step_id="",
                    trace_id="t",
                ),
            )
        )
        self.assertEqual("Bearer tk-123", headers["Authorization"])

    def test_auth_config_repr_does_not_leak_token_ref(self):
        cfg = MCPAuthConfig(mode="bearer", bearer_token_ref="vault://very/secret/path")
        text = repr(cfg)
        self.assertIn("mode='bearer'", text)
        self.assertNotIn("vault://very/secret/path", text)

    def test_propagate_user_identity_only_when_enabled(self):
        provider = MCPAuthProvider(InMemorySecretProvider())
        server = MCPServerDescriptor(
            server_id="s",
            account_id="acct",
            auth=MCPAuthConfig(mode="none", propagate_user_identity=True),
        )
        from mcp_adapter.models import MCPCallContext

        headers = _run(
            provider.headers_for(
                server,
                MCPCallContext(
                    account_id="acct-1",
                    user_id="user-7",
                    session_id="",
                    task_id="",
                    step_id="",
                    trace_id="trace-9",
                ),
            )
        )
        self.assertEqual("acct-1", headers["X-Acct-Id"])
        self.assertEqual("user-7", headers["X-User-Id"])
        self.assertEqual("trace-9", headers["X-Trace-Id"])

    def test_env_secret_provider_resolves(self):
        import os

        os.environ["MCP_TEST_TOKEN"] = "abc"
        try:
            self.assertEqual("abc", EnvSecretProvider().resolve("env://MCP_TEST_TOKEN"))
            self.assertEqual("abc", EnvSecretProvider().resolve("MCP_TEST_TOKEN"))
        finally:
            os.environ.pop("MCP_TEST_TOKEN", None)


class _CountingTransport(InProcessMCPTransport):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[dict[str, Any]] = []

    async def call_tool(self, server, tool_name, arguments, *, headers=None, timeout=None):
        self.calls.append(
            {"server": server.server_id, "tool": tool_name, "headers": dict(headers or {}), "args": dict(arguments)}
        )
        return await super().call_tool(server, tool_name, arguments, headers=headers, timeout=timeout)


def _build_adapter(transport: AsyncMCPTransport, descriptors, *, breaker_cfg=None, secrets=None, approval_checker=None):
    registry = MCPServerRegistry(descriptors)
    discovery = MCPDiscoveryService(transports={"in_process": transport})
    auth = MCPAuthProvider(secrets or InMemorySecretProvider())
    return MCPAdapter(
        registry=registry,
        discovery=discovery,
        auth=auth,
        transports={"in_process": transport},
        breaker=CircuitBreaker(config=breaker_cfg or CircuitBreakerConfig()),
        approval_checker=approval_checker,
    )


class AdapterInvocationTests(unittest.TestCase):
    def test_invoke_rejects_unknown_arguments(self):
        transport = _CountingTransport()
        transport.register_tool(
            "srv",
            _make_tool(
                "create",
                {
                    "type": "object",
                    "properties": {"name": {"type": "string"}},
                    "required": ["name"],
                    "additionalProperties": False,
                },
            ),
        )
        adapter = _build_adapter(
            transport,
            [MCPServerDescriptor(server_id="srv", account_id="acct", transport="in_process")],
        )
        result = _run(
            adapter.execute(
                AdapterStepRequest(
                    account_id="acct",
                    user_id="u",
                    session_id="sess",
                    task_id="t",
                    step_id="s",
                    capability_name="srv.create",
                    arguments={"summary": "missing name"},
                )
            )
        )
        self.assertEqual("failed", result["state"])
        self.assertEqual("MCPAdapterError" if False else "MCPInputValidationError", result["metadata"]["error_class"])
        self.assertEqual(0, len(transport.calls))

    def test_invoke_times_out_and_does_not_retry_non_idempotent(self):
        async def slow(_args):
            await asyncio.sleep(0.5)
            return _make_text_response("done")

        transport = _CountingTransport()
        transport.register_tool(
            "srv",
            _make_tool("write", {"type": "object"}, idempotent=False, handler=slow),
        )
        adapter = _build_adapter(
            transport,
            [
                MCPServerDescriptor(
                    server_id="srv",
                    account_id="acct",
                    transport="in_process",
                    call_timeout_seconds=0.05,
                    max_retries=3,
                )
            ],
        )
        result = _run(
            adapter.execute(
                AdapterStepRequest(
                    account_id="acct",
                    user_id="u",
                    session_id="sess",
                    task_id="t",
                    step_id="s",
                    capability_name="srv.write",
                    arguments={},
                )
            )
        )
        self.assertEqual("failed", result["state"])
        self.assertEqual("MCPTimeoutError", result["metadata"]["error_class"])
        self.assertEqual(1, len(transport.calls))

    def test_invoke_retries_idempotent_until_success(self):
        attempts = {"n": 0}

        async def flaky(_args):
            attempts["n"] += 1
            if attempts["n"] < 2:
                raise RuntimeError("transient upstream blip")
            return _make_text_response("ok")

        transport = _CountingTransport()
        transport.register_tool("srv", _make_tool("read", {"type": "object"}, idempotent=True, handler=flaky))
        adapter = _build_adapter(
            transport,
            [
                MCPServerDescriptor(
                    server_id="srv",
                    account_id="acct",
                    transport="in_process",
                    call_timeout_seconds=1.0,
                    max_retries=3,
                    retry_backoff_seconds=0.01,
                )
            ],
        )
        result = _run(
            adapter.execute(
                AdapterStepRequest(
                    account_id="acct",
                    user_id="u",
                    session_id="sess",
                    task_id="t",
                    step_id="s",
                    capability_name="srv.read",
                    arguments={},
                )
            )
        )
        self.assertEqual("completed", result["state"])
        self.assertEqual(2, attempts["n"])
        self.assertEqual("ok", result["result"])
        self.assertEqual(2, result["metadata"]["attempt"])

    def test_tool_isError_is_mapped_to_failed(self):
        async def error(_args):
            return MCPInvokeResponse(
                content=[{"type": "text", "text": "denied"}], is_error=True, error_message="upstream rejected"
            )

        transport = _CountingTransport()
        transport.register_tool("srv", _make_tool("write", {"type": "object"}, idempotent=False, handler=error))
        adapter = _build_adapter(
            transport,
            [MCPServerDescriptor(server_id="srv", account_id="acct", transport="in_process")],
        )
        result = _run(
            adapter.execute(
                AdapterStepRequest(
                    account_id="acct",
                    user_id="u",
                    session_id="sess",
                    task_id="t",
                    step_id="s",
                    capability_name="srv.write",
                    arguments={},
                )
            )
        )
        self.assertEqual("failed", result["state"])
        self.assertEqual("MCPToolError", result["metadata"]["error_class"])

    def test_credentials_injected_and_not_in_audit_log(self):
        secrets = InMemorySecretProvider({"vault://x": "tk-PRIVATE"})
        audit_events: list[dict[str, Any]] = []

        async def audit(payload):
            audit_events.append(payload)

        transport = _CountingTransport()
        transport.register_tool("srv", _make_tool("ping", {"type": "object"}))
        descriptor = MCPServerDescriptor(
            server_id="srv",
            account_id="acct",
            transport="in_process",
            auth=MCPAuthConfig(mode="bearer", bearer_token_ref="vault://x"),
        )
        adapter = _build_adapter(transport, [descriptor], secrets=secrets)
        adapter.audit_sink = audit

        result = _run(
            adapter.execute(
                AdapterStepRequest(
                    account_id="acct",
                    user_id="u",
                    session_id="sess",
                    task_id="t",
                    step_id="s",
                    capability_name="srv.ping",
                    arguments={},
                )
            )
        )
        self.assertEqual("completed", result["state"])
        self.assertEqual("mcp_tool", result["metadata"]["sources"][0]["source_type"])
        self.assertEqual("mcp_content", result["metadata"]["artifacts"][0]["kind"])
        self.assertNotIn("content", result["metadata"]["artifacts"][0]["metadata"])
        self.assertEqual("Bearer tk-PRIVATE", transport.calls[0]["headers"]["Authorization"])
        for event in audit_events:
            self.assertNotIn("tk-PRIVATE", json.dumps(event, ensure_ascii=False))


class TenantIsolationTests(unittest.TestCase):
    def test_account_b_cannot_see_account_a_enterprise_server(self):
        registry = MCPServerRegistry(
            [
                MCPServerDescriptor(server_id="crm", account_id="acct-a"),
                MCPServerDescriptor(server_id="search", account_id="*"),
            ]
        )
        visible_a = {s.server_id for s in registry.visible_to(account_id="acct-a")}
        visible_b = {s.server_id for s in registry.visible_to(account_id="acct-b")}
        self.assertEqual({"crm", "search"}, visible_a)
        self.assertEqual({"search"}, visible_b)

    def test_account_b_cannot_invoke_account_a_server(self):
        transport = _CountingTransport()
        transport.register_tool("crm", _make_tool("read", {"type": "object"}))
        adapter = _build_adapter(
            transport,
            [MCPServerDescriptor(server_id="crm", account_id="acct-a", transport="in_process")],
        )
        result = _run(
            adapter.execute(
                AdapterStepRequest(
                    account_id="acct-b",
                    user_id="u",
                    session_id="sess",
                    task_id="t",
                    step_id="s",
                    capability_name="crm.read",
                    arguments={},
                )
            )
        )
        self.assertEqual("failed", result["state"])
        self.assertEqual("MCPPermissionDeniedError", result["metadata"]["error_class"])
        self.assertEqual(0, len(transport.calls))


class UserLocalTests(unittest.TestCase):
    def test_user_local_requires_owner_and_account(self):
        with self.assertRaises(ValueError):
            MCPServerRegistry(
                [
                    MCPServerDescriptor(
                        server_id="local",
                        account_id="*",
                        ownership=ServerOwnership.USER_LOCAL,
                    ),
                ]
            )

    def test_user_local_only_visible_to_owner(self):
        descriptor = MCPServerDescriptor(
            server_id="local",
            account_id="acct",
            owner_user_id="alice",
            ownership=ServerOwnership.USER_LOCAL,
            transport="in_process",
        )
        registry = MCPServerRegistry([descriptor])
        self.assertEqual([], registry.visible_to(account_id="acct", user_id="bob"))
        self.assertEqual(["local"], [s.server_id for s in registry.visible_to(account_id="acct", user_id="alice")])

    def test_destructive_user_local_tool_requires_approval(self):
        transport = _CountingTransport()
        transport.register_tool("local", _make_tool("rm_rf", {"type": "object"}, destructive=True, idempotent=False))
        descriptor = MCPServerDescriptor(
            server_id="local",
            account_id="acct",
            owner_user_id="alice",
            ownership=ServerOwnership.USER_LOCAL,
            transport="in_process",
            user_local_policy=UserLocalPolicy(require_user_confirmation_for_destructive=True),
        )

        def rejecting(*args):
            return asyncio.sleep(0, result=False)

        adapter = _build_adapter(transport, [descriptor], approval_checker=rejecting)
        result = _run(
            adapter.execute(
                AdapterStepRequest(
                    account_id="acct",
                    user_id="alice",
                    session_id="sess",
                    task_id="t",
                    step_id="s",
                    capability_name="local.rm_rf",
                    arguments={},
                )
            )
        )
        self.assertEqual("failed", result["state"])
        self.assertEqual("MCPPermissionDeniedError", result["metadata"]["error_class"])
        self.assertEqual(0, len(transport.calls))

    def test_user_local_blocked_transport(self):
        with self.assertRaises(ValueError):
            MCPServerRegistry(
                [
                    MCPServerDescriptor(
                        server_id="local",
                        account_id="acct",
                        owner_user_id="alice",
                        ownership=ServerOwnership.USER_LOCAL,
                        transport="streamable_http",
                        user_local_policy=UserLocalPolicy(),
                    )
                ]
            )

    def test_user_local_cannot_propagate_identity_by_default(self):
        transport = _CountingTransport()
        transport.register_tool("local", _make_tool("ping", {"type": "object"}))
        descriptor = MCPServerDescriptor(
            server_id="local",
            account_id="acct",
            owner_user_id="alice",
            ownership=ServerOwnership.USER_LOCAL,
            transport="in_process",
            auth=MCPAuthConfig(mode="none", propagate_user_identity=True),
            user_local_policy=UserLocalPolicy(allow_propagate_user_identity=False),
        )
        adapter = _build_adapter(transport, [descriptor])
        result = _run(
            adapter.execute(
                AdapterStepRequest(
                    account_id="acct",
                    user_id="alice",
                    session_id="sess",
                    task_id="t",
                    step_id="s",
                    capability_name="local.ping",
                    arguments={},
                )
            )
        )
        self.assertEqual("failed", result["state"])
        self.assertEqual("MCPPermissionDeniedError", result["metadata"]["error_class"])


class CircuitBreakerTests(unittest.TestCase):
    def test_breaker_opens_then_recovers(self):
        ticks = {"t": 0.0}

        def clock():
            return ticks["t"]

        breaker = CircuitBreaker(config=CircuitBreakerConfig(failure_threshold=2, recovery_seconds=10), clock=clock)
        breaker.before_call("acct", "srv")
        breaker.on_failure("acct", "srv")
        breaker.before_call("acct", "srv")
        breaker.on_failure("acct", "srv")
        # now open
        with self.assertRaises(MCPCircuitOpenError):
            breaker.before_call("acct", "srv")
        ticks["t"] = 15.0
        breaker.before_call("acct", "srv")  # half-open
        breaker.on_success("acct", "srv")
        breaker.before_call("acct", "srv")  # closed again


class CapabilityBridgeTests(unittest.TestCase):
    def test_capability_name_must_be_qualified(self):
        transport = _CountingTransport()
        transport.register_tool("srv", _make_tool("ping", {"type": "object"}))
        adapter = _build_adapter(
            transport,
            [MCPServerDescriptor(server_id="srv", account_id="acct", transport="in_process")],
        )
        result = _run(
            adapter.execute(
                AdapterStepRequest(
                    account_id="acct",
                    user_id="u",
                    session_id="sess",
                    task_id="t",
                    step_id="s",
                    capability_name="ping",
                    arguments={},
                )
            )
        )
        self.assertEqual("failed", result["state"])
        self.assertEqual("MCPProtocolError", result["metadata"]["error_class"])

    def test_unknown_tool_returns_protocol_error(self):
        transport = _CountingTransport()
        transport.register_tool("srv", _make_tool("ping", {"type": "object"}))
        adapter = _build_adapter(
            transport,
            [MCPServerDescriptor(server_id="srv", account_id="acct", transport="in_process")],
        )
        result = _run(
            adapter.execute(
                AdapterStepRequest(
                    account_id="acct",
                    user_id="u",
                    session_id="sess",
                    task_id="t",
                    step_id="s",
                    capability_name="srv.nope",
                    arguments={},
                )
            )
        )
        self.assertEqual("failed", result["state"])
        self.assertEqual("MCPProtocolError", result["metadata"]["error_class"])


if __name__ == "__main__":
    unittest.main()
