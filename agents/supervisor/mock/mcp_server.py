"""Local mock MCP server.

Implements the JSON-RPC 2.0 subset our `HttpMCPTransport` exercises:
  * `initialize`
  * `tools/list`
  * `tools/call`

Run:

    cd agents/supervisor
    uvicorn mock.mcp_server:app --host 127.0.0.1 --port 9000

Configure supervisor against it:

    export SUPERVISOR_ENABLE_MCP=true
    export SUPERVISOR_MCP_SERVERS='[
      {
        "server_id": "demo",
        "account_id": "*",
        "transport": "http",
        "endpoint": "http://127.0.0.1:9000",
        "auth": {"mode": "bearer", "bearer_token_ref": "env://MCP_DEMO_TOKEN"}
      }
    ]'
    export MCP_DEMO_TOKEN=local-dev-token
"""

from __future__ import annotations

import os
import time
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request

app = FastAPI(title="Local Mock MCP Server")


# ---- Tool registry -------------------------------------------------------


def _echo(arguments: dict[str, Any]) -> dict[str, Any]:
    text = arguments.get("text", "")
    return {
        "content": [{"type": "text", "text": str(text)}],
        "isError": False,
    }


def _now(arguments: dict[str, Any]) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": str(int(time.time()))}],
        "isError": False,
    }


def _fail(arguments: dict[str, Any]) -> dict[str, Any]:
    reason = arguments.get("reason") or "intentional failure"
    return {
        "content": [{"type": "text", "text": reason}],
        "isError": True,
        "errorCode": "demo_failed",
    }


TOOLS: dict[str, dict[str, Any]] = {
    "echo": {
        "definition": {
            "name": "echo",
            "title": "Echo",
            "description": "Return the input text verbatim.",
            "inputSchema": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
                "additionalProperties": False,
            },
            "annotations": {"idempotentHint": True, "destructiveHint": False},
        },
        "handler": _echo,
    },
    "now": {
        "definition": {
            "name": "now",
            "title": "Now",
            "description": "Return the current unix timestamp.",
            "inputSchema": {"type": "object", "additionalProperties": False},
            "annotations": {"idempotentHint": False, "destructiveHint": False},
        },
        "handler": _now,
    },
    "fail": {
        "definition": {
            "name": "fail",
            "title": "Fail",
            "description": "Always returns isError=true. Useful for testing error mapping.",
            "inputSchema": {
                "type": "object",
                "properties": {"reason": {"type": "string"}},
                "additionalProperties": False,
            },
            "annotations": {"idempotentHint": True, "destructiveHint": False},
        },
        "handler": _fail,
    },
}


# ---- JSON-RPC handling ---------------------------------------------------


def _check_auth(authorization: str | None) -> None:
    expected = os.getenv("MCP_DEMO_TOKEN", "").strip()
    if not expected:
        return
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="missing bearer token")
    if authorization.removeprefix("Bearer ").strip() != expected:
        raise HTTPException(status_code=401, detail="invalid bearer token")


def _success(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _error(req_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": err}


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/")
async def jsonrpc(request: Request, authorization: str | None = Header(default=None)):
    _check_auth(authorization)
    payload = await request.json()
    if not isinstance(payload, dict):
        return _error(None, -32600, "request must be a JSON object")
    req_id = payload.get("id")
    method = payload.get("method")
    params = payload.get("params") or {}

    if method == "initialize":
        return _success(
            req_id,
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "mock-mcp", "version": "0.0.1"},
            },
        )

    if method == "tools/list":
        return _success(req_id, {"tools": [t["definition"] for t in TOOLS.values()]})

    if method == "tools/call":
        name = str(params.get("name") or "")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return _error(req_id, -32602, "arguments must be an object")
        tool = TOOLS.get(name)
        if tool is None:
            return _error(req_id, -32601, f"unknown tool {name!r}")
        return _success(req_id, tool["handler"](arguments))

    return _error(req_id, -32601, f"unknown method {method!r}")
