#!/usr/bin/env bash
# Launch the ArkClaw test console (standalone FastAPI app + SPA).
#
# Usage:
#   cd agents/supervisor
#   bash scripts/run_test_console.sh
#
# Configuration (all optional):
#   CONSOLE_HOST=127.0.0.1
#   CONSOLE_PORT=8001
#   SUPERVISOR_FILES_IDRIVER_ROOT=/tmp/idriver/console
#   CONSOLE_DEFAULT_ACCOUNT=acct-demo
#   CONSOLE_DEFAULT_USER=alice
#
# Stop with Ctrl+C.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
SUPERVISOR_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
HOST="${CONSOLE_HOST:-127.0.0.1}"
PORT="${CONSOLE_PORT:-8001}"
LOG_DIR="${SUPERVISOR_LOG_DIR:-$SUPERVISOR_ROOT/logs/console}"
LOG_FILE="$LOG_DIR/console.log"

cd "$SUPERVISOR_ROOT"

if ! command -v uvicorn >/dev/null 2>&1; then
  echo "[run_test_console] ERROR: uvicorn not found; pip install 'fastapi[standard]' uvicorn" >&2
  exit 1
fi

mkdir -p "$LOG_DIR"
mkdir -p "${SUPERVISOR_FILES_IDRIVER_ROOT:-/tmp/idriver/console}"

echo "[run_test_console] supervisor: $SUPERVISOR_ROOT"
echo "[run_test_console] open:       http://$HOST:$PORT/"
echo "[run_test_console] logs:       $LOG_FILE"
echo "[run_test_console] tail -f:    tail -f \"$LOG_FILE\""
echo "[run_test_console] verify:     curl -s http://$HOST:$PORT/api/health | python3 -m json.tool"
echo "[run_test_console] press Ctrl+C to stop"

# Stream stdout + stderr to both the terminal and the log file so the user
# can scroll back without losing the live tail.
exec uvicorn test_console_server:app --host "$HOST" --port "$PORT" --reload 2>&1 | tee "$LOG_FILE"
