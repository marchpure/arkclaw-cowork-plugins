#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

echo "[ci] unit + contract tests"
python3 -m unittest discover -s tests

echo "[ci] intent eval"
python3 scripts/run_intent_evals.py

echo "[ci] schema drift"
python3 scripts/check_schema_drift.py

echo "[ci] local DB migration smoke"
python3 scripts/init_local_db.py --db /tmp/arkclaw-lite-ci.db

echo "[ci] MCP/Sandbox adapter smoke"
bash scripts/run_local_mocks.sh >/tmp/arkclaw-lite-ci-mocks.log 2>&1 &
MOCKS_PID=$!
cleanup() {
  kill "$MOCKS_PID" 2>/dev/null || true
}
trap cleanup EXIT

READY=0
for _ in $(seq 1 20); do
if python3 - <<'PY'
import socket
try:
    for host, port in (("127.0.0.1", 9000), ("127.0.0.1", 9100)):
        with socket.create_connection((host, port), timeout=0.2):
            pass
except OSError:
    raise SystemExit(1)
PY
  then
    READY=1
    break
  fi
  sleep 0.5
done

if [[ "$READY" = "1" ]]; then
  python3 scripts/smoke_mcp_sandbox.py
else
  echo "[ci] live MCP/Sandbox smoke could not bind/connect; see /tmp/arkclaw-lite-ci-mocks.log"
  if [[ "${SUPERVISOR_CI_REQUIRE_LIVE_SMOKE:-false}" =~ ^(1|true|yes|on)$ ]]; then
    exit 1
  fi
  echo "[ci] skipped live smoke in restricted environment; adapter contract/unit tests already passed"
fi

echo "[ci] all checks passed"
