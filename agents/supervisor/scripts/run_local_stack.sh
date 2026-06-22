#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

export MCP_HOST="${MCP_HOST:-127.0.0.1}"
export MCP_PORT="${MCP_PORT:-9000}"
export SANDBOX_HOST="${SANDBOX_HOST:-127.0.0.1}"
export SANDBOX_PORT="${SANDBOX_PORT:-9100}"
export MCP_DEMO_TOKEN="${MCP_DEMO_TOKEN:-local-dev-token}"

export SUPERVISOR_ENABLE_MCP="${SUPERVISOR_ENABLE_MCP:-true}"
export SUPERVISOR_LOCAL_STACK_FORCE_MOCKS="${SUPERVISOR_LOCAL_STACK_FORCE_MOCKS:-true}"
export SUPERVISOR_MCP_SERVERS="${SUPERVISOR_MCP_SERVERS:-[{\"server_id\":\"demo\",\"account_id\":\"*\",\"transport\":\"http\",\"endpoint\":\"http://${MCP_HOST}:${MCP_PORT}\",\"auth\":{\"mode\":\"bearer\",\"bearer_token_ref\":\"env://MCP_DEMO_TOKEN\"}}]}"

export SUPERVISOR_ENABLE_SANDBOX="${SUPERVISOR_ENABLE_SANDBOX:-true}"
export SUPERVISOR_SANDBOX_BACKEND="${SUPERVISOR_SANDBOX_BACKEND:-http}"
export SUPERVISOR_SANDBOX_BASE_URL="${SUPERVISOR_SANDBOX_BASE_URL:-http://${SANDBOX_HOST}:${SANDBOX_PORT}}"
export SUPERVISOR_SANDBOX_POLICY="${SUPERVISOR_SANDBOX_POLICY:-{\"defaults\":{\"allow_skills\":[\"echo\"],\"destructive_skills\":[]}}}"

echo "[run_local_stack] starting mock MCP + Sandbox"
bash scripts/run_local_mocks.sh &
MOCKS_PID=$!

cleanup() {
  echo "[run_local_stack] stopping mock stack..."
  kill "$MOCKS_PID" 2>/dev/null || true
}
trap cleanup INT TERM EXIT

sleep "${SUPERVISOR_LOCAL_STACK_BOOT_WAIT_SECONDS:-2}"

echo "[run_local_stack] starting driver + console"
echo "[run_local_stack] observability: /observability/dashboard and /console/api/observability/dashboard"
bash scripts/run_local_dev.sh
