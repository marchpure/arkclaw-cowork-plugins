#!/usr/bin/env bash
# Launch local mock MCP server + local mock Sandbox runner side-by-side.
#
# Usage:
#   cd agents/supervisor
#   bash scripts/run_local_mocks.sh
#
# Stop with Ctrl+C; the trap below kills both children.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
SUPERVISOR_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
LOG_DIR="${SUPERVISOR_LOG_DIR:-$SUPERVISOR_ROOT/logs/mocks}"
mkdir -p "$LOG_DIR"

MCP_HOST="${MCP_HOST:-127.0.0.1}"
MCP_PORT="${MCP_PORT:-9000}"
SANDBOX_HOST="${SANDBOX_HOST:-127.0.0.1}"
SANDBOX_PORT="${SANDBOX_PORT:-9100}"
IDRIVER_ROOT="${SANDBOX_IDRIVER_ROOT:-/tmp/idriver}"

mkdir -p "$IDRIVER_ROOT"

ensure_port_available() {
  local port="$1"
  local pids=""
  pids="$(lsof -nP -iTCP:"$port" -sTCP:LISTEN -t 2>/dev/null | tr '\n' ' ' | xargs || true)"
  if [[ -z "$pids" ]]; then
    return 0
  fi
  echo "[run_local_mocks] port $port is in use by PID(s): $pids, stopping them."
  kill $pids 2>/dev/null || true
  sleep 1
  pids="$(lsof -nP -iTCP:"$port" -sTCP:LISTEN -t 2>/dev/null | tr '\n' ' ' | xargs || true)"
  if [[ -n "$pids" ]]; then
    echo "[run_local_mocks] force killing remaining PID(s) on port $port: $pids"
    kill -9 $pids 2>/dev/null || true
    sleep 1
  fi
}

ensure_port_available "$MCP_PORT"
ensure_port_available "$SANDBOX_PORT"

echo "[run_local_mocks] supervisor root: $SUPERVISOR_ROOT"
echo "[run_local_mocks] logs:            $LOG_DIR"
echo "[run_local_mocks] idriver root:    $IDRIVER_ROOT"
echo "[run_local_mocks] MCP:             http://$MCP_HOST:$MCP_PORT"
echo "[run_local_mocks] Sandbox:         http://$SANDBOX_HOST:$SANDBOX_PORT"

cd "$SUPERVISOR_ROOT"

# Pick up Python env automatically; uvicorn must be installed in the active env.
if ! command -v uvicorn >/dev/null 2>&1; then
  echo "[run_local_mocks] ERROR: uvicorn not found in PATH; pip install 'fastapi[standard]' uvicorn first." >&2
  exit 1
fi

MCP_LOG="$LOG_DIR/mcp_server.log"
SANDBOX_LOG="$LOG_DIR/sandbox_server.log"

uvicorn mock.mcp_server:app \
  --host "$MCP_HOST" --port "$MCP_PORT" \
  >"$MCP_LOG" 2>&1 &
MCP_PID=$!
echo "[run_local_mocks] mcp pid=$MCP_PID log=$MCP_LOG"

SANDBOX_IDRIVER_ROOT="$IDRIVER_ROOT" uvicorn mock.sandbox_server:app \
  --host "$SANDBOX_HOST" --port "$SANDBOX_PORT" \
  >"$SANDBOX_LOG" 2>&1 &
SANDBOX_PID=$!
echo "[run_local_mocks] sandbox pid=$SANDBOX_PID log=$SANDBOX_LOG"

trap 'echo "[run_local_mocks] stopping..."; kill $MCP_PID $SANDBOX_PID 2>/dev/null || true' INT TERM

wait $MCP_PID $SANDBOX_PID
