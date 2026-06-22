#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

# 先加载本地 .env，再设置脚本默认值。
# 这样真实 API key 会优先生效，不会被 smoke test 占位值覆盖。
if [[ -f .env ]]; then
  set -a
  source .env
  set +a
fi

# 这个脚本用于最小本地启动：不拉 ResourceService，不启用外部 Memory/Knowledge。
# 如果 .env 中已经配置了真实值，下面的默认值不会覆盖用户配置。
export ACTUAL_URL="${ACTUAL_URL:-http://127.0.0.1:8000}"
export ACTUAL_URL_API_KEY="${ACTUAL_URL_API_KEY:-dev-token}"
export SUPERVISOR_HOST="${SUPERVISOR_HOST:-127.0.0.1}"
export SUPERVISOR_PORT="${SUPERVISOR_PORT:-8000}"
export SUPERVISOR_SESSION_BACKEND="${SUPERVISOR_SESSION_BACKEND:-local}"
export SUPERVISOR_ENABLE_MEMORY="${SUPERVISOR_ENABLE_MEMORY:-false}"
export SUPERVISOR_ENABLE_KNOWLEDGEBASE="${SUPERVISOR_ENABLE_KNOWLEDGEBASE:-false}"
# Mount the test console at /console for local dev by default
# (chat / seed / smoke / files / adapter run / SSE). Disable with SUPERVISOR_ENABLE_TEST_CONSOLE=false.
export SUPERVISOR_ENABLE_TEST_CONSOLE="${SUPERVISOR_ENABLE_TEST_CONSOLE:-true}"
export SUPERVISOR_ENABLE_FILE_QA="${SUPERVISOR_ENABLE_FILE_QA:-true}"
export SUPERVISOR_ENABLE_MULTIMODAL="${SUPERVISOR_ENABLE_MULTIMODAL:-true}"
# Console writes uploaded files here. Default to a writable tmp dir so the
# seed button on /console works without sudo for /idriver.
export SUPERVISOR_FILES_IDRIVER_ROOT="${SUPERVISOR_FILES_IDRIVER_ROOT:-/tmp/idriver/dev}"
export SUPERVISOR_RESOURCE_IDS="${SUPERVISOR_RESOURCE_IDS:-}"
export ACCOUNT_ID="${ACCOUNT_ID:-local-account}"
export SUPERVISOR_REQUIRE_TRUSTED_IDENTITY="${SUPERVISOR_REQUIRE_TRUSTED_IDENTITY:-false}"
export SUPERVISOR_LOG_DIR="${SUPERVISOR_LOG_DIR:-logs}"
export SUPERVISOR_LOG_LEVEL="${SUPERVISOR_LOG_LEVEL:-INFO}"

ensure_port_available() {
  local port="$1"
  local pids=""

  if [[ -z "$port" ]]; then
    return 0
  fi

  if ! [[ "$port" =~ ^[0-9]+$ ]]; then
    echo "[run_local_dev] invalid port: $port" >&2
    return 1
  fi

  pids="$(lsof -nP -iTCP:"$port" -sTCP:LISTEN -t 2>/dev/null | tr '\n' ' ' | xargs || true)"
  if [[ -z "$pids" ]]; then
    return 0
  fi

  echo "[run_local_dev] port $port is in use by PID(s): $pids, stopping them before restart."
  kill $pids 2>/dev/null || true
  sleep 1

  pids="$(lsof -nP -iTCP:"$port" -sTCP:LISTEN -t 2>/dev/null | tr '\n' ' ' | xargs || true)"
  if [[ -z "$pids" ]]; then
    return 0
  fi

  echo "[run_local_dev] force killing remaining PID(s) on port $port: $pids"
  kill -9 $pids 2>/dev/null || true
  sleep 1

  pids="$(lsof -nP -iTCP:"$port" -sTCP:LISTEN -t 2>/dev/null | tr '\n' ' ' | xargs || true)"
  if [[ -n "$pids" ]]; then
    echo "[run_local_dev] failed to free port $port, remaining PID(s): $pids" >&2
    return 1
  fi
}

# 没有模型 key 时，veADK 会尝试联网获取 ARK token。
# 本地 smoke test 只测服务启动和 /health 时，用占位 key 避免启动阶段访问外网。
# 真正调用 Chat / Planner 前，请在 .env 中填入真实 MODEL_AGENT_API_KEY。
export MODEL_AGENT_NAME="${MODEL_AGENT_NAME:-local-dev-model}"
export MODEL_AGENT_PROVIDER="${MODEL_AGENT_PROVIDER:-openai}"
export MODEL_AGENT_API_BASE="${MODEL_AGENT_API_BASE:-http://127.0.0.1:65535/v1}"
export MODEL_AGENT_API_KEY="${MODEL_AGENT_API_KEY:-local-dev-placeholder}"

if [[ "${SUPERVISOR_LOCAL_STACK_FORCE_MOCKS:-false}" =~ ^(1|true|yes|on)$ ]]; then
  export MCP_HOST="${MCP_HOST:-127.0.0.1}"
  export MCP_PORT="${MCP_PORT:-9000}"
  export SANDBOX_HOST="${SANDBOX_HOST:-127.0.0.1}"
  export SANDBOX_PORT="${SANDBOX_PORT:-9100}"
  export MCP_DEMO_TOKEN="${MCP_DEMO_TOKEN:-local-dev-token}"
  export SUPERVISOR_ENABLE_MCP=true
  export SUPERVISOR_MCP_SERVERS="[{\"server_id\":\"demo\",\"account_id\":\"*\",\"transport\":\"http\",\"endpoint\":\"http://${MCP_HOST}:${MCP_PORT}\",\"auth\":{\"mode\":\"bearer\",\"bearer_token_ref\":\"env://MCP_DEMO_TOKEN\"}}]"
  export SUPERVISOR_ENABLE_SANDBOX=true
  export SUPERVISOR_SANDBOX_BACKEND=http
  export SUPERVISOR_SANDBOX_BASE_URL="http://${SANDBOX_HOST}:${SANDBOX_PORT}"
  export SUPERVISOR_SANDBOX_POLICY='{"defaults":{"allow_skills":["echo"],"destructive_skills":[]}}'
fi

ensure_port_available "$SUPERVISOR_PORT"

echo "[run_local_dev] driver:  http://${SUPERVISOR_HOST}:${SUPERVISOR_PORT}/"
if [ "${SUPERVISOR_ENABLE_TEST_CONSOLE}" = "true" ]; then
  echo "[run_local_dev] console: http://${SUPERVISOR_HOST}:${SUPERVISOR_PORT}/console/"
else
  echo "[run_local_dev] console: disabled (export SUPERVISOR_ENABLE_TEST_CONSOLE=true to enable)"
fi
echo "[run_local_dev] observability: http://${SUPERVISOR_HOST}:${SUPERVISOR_PORT}/observability/dashboard"

python3 driver/driver.py
