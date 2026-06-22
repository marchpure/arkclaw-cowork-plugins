from __future__ import annotations

import asyncio
import json
import unittest
from typing import Any

import httpx

from test_support import install_test_stubs

install_test_stubs()

from mcp_adapter import (  # noqa: E402
    HttpMCPTransport,
    MCPAuthError,
    MCPProtocolError,
    MCPRateLimitError,
    MCPServerDescriptor,
    MCPTransportError,
)


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _factory_for(handler):
    def _factory(server):
        return httpx.AsyncClient(
            base_url=server.endpoint or "http://mcp.test",
            transport=httpx.MockTransport(handler),
        )

    return _factory


def _descriptor(**overrides) -> MCPServerDescriptor:
    base = dict(
        server_id="demo",
        account_id="acct",
        transport="http",
        endpoint="http://mcp.test",
        call_timeout_seconds=2.0,
    )
    base.update(overrides)
    return MCPServerDescriptor(**base)


class HttpMCPTransportTests(unittest.TestCase):
    def test_list_tools_parses_jsonrpc_result(self):
        def handler(request: httpx.Request) -> httpx.Response:
            payload = json.loads(request.content.decode())
            self.assertEqual("tools/list", payload["method"])
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": payload["id"],
                    "result": {
                        "tools": [
                            {"name": "echo", "inputSchema": {"type": "object"}},
                            {"name": "ignored", "inputSchema": "not-a-dict"},
                            "broken-tool",
                        ]
                    },
                },
            )

        transport = HttpMCPTransport(_client_factory=_factory_for(handler))
        tools = _run(transport.list_tools(_descriptor()))
        names = [t["name"] for t in tools]
        self.assertIn("echo", names)
        self.assertIn("ignored", names)
        self.assertEqual(2, len(tools))

    def test_call_tool_extracts_content_and_is_error(self):
        def handler(request: httpx.Request) -> httpx.Response:
            payload = json.loads(request.content.decode())
            self.assertEqual("tools/call", payload["method"])
            self.assertEqual({"name": "echo", "arguments": {"x": 1}}, payload["params"])
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": payload["id"],
                    "result": {
                        "content": [{"type": "text", "text": "hi"}, "garbage"],
                        "isError": False,
                    },
                },
            )

        transport = HttpMCPTransport(_client_factory=_factory_for(handler))
        response = _run(transport.call_tool(_descriptor(), "echo", {"x": 1}))
        self.assertFalse(response.is_error)
        self.assertEqual([{"type": "text", "text": "hi"}], response.content)

    def test_call_tool_iserror_carries_text(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": "1",
                    "result": {
                        "content": [{"type": "text", "text": "blocked by policy"}],
                        "isError": True,
                        "errorCode": "policy",
                    },
                },
            )

        transport = HttpMCPTransport(_client_factory=_factory_for(handler))
        response = _run(transport.call_tool(_descriptor(), "echo", {}))
        self.assertTrue(response.is_error)
        self.assertEqual("policy", response.error_code)
        self.assertEqual("blocked by policy", response.error_message)

    def test_401_raises_auth_error(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(401, text="forbidden")

        transport = HttpMCPTransport(_client_factory=_factory_for(handler))
        with self.assertRaises(MCPAuthError):
            _run(transport.call_tool(_descriptor(), "x", {}))

    def test_429_raises_rate_limit(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(429, headers={"Retry-After": "5"}, text="slow down")

        transport = HttpMCPTransport(_client_factory=_factory_for(handler))
        with self.assertRaises(MCPRateLimitError) as cm:
            _run(transport.call_tool(_descriptor(), "x", {}))
        self.assertEqual("5", cm.exception.details["retry_after"])

    def test_500_raises_transport_error(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(503, text="upstream down")

        transport = HttpMCPTransport(_client_factory=_factory_for(handler))
        with self.assertRaises(MCPTransportError):
            _run(transport.call_tool(_descriptor(), "x", {}))

    def test_jsonrpc_error_block_raises_protocol_error(self):
        def handler(request: httpx.Request) -> httpx.Response:
            payload = json.loads(request.content.decode())
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": payload["id"],
                    "error": {"code": -32601, "message": "method not found"},
                },
            )

        transport = HttpMCPTransport(_client_factory=_factory_for(handler))
        with self.assertRaises(MCPProtocolError) as cm:
            _run(transport.call_tool(_descriptor(), "x", {}))
        self.assertEqual("method not found", cm.exception.message)

    def test_headers_are_forwarded(self):
        captured: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["auth"] = request.headers.get("Authorization")
            captured["proto"] = request.headers.get("MCP-Protocol-Version")
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": "1",
                    "result": {"content": [{"type": "text", "text": "ok"}], "isError": False},
                },
            )

        transport = HttpMCPTransport(_client_factory=_factory_for(handler))
        _run(transport.call_tool(_descriptor(), "echo", {}, headers={"Authorization": "Bearer t"}))
        self.assertEqual("Bearer t", captured["auth"])
        self.assertEqual(transport.protocol_version, captured["proto"])


if __name__ == "__main__":
    unittest.main()
