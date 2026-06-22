"""Standalone test console server.

This is a thin shell:
  * builds default `ConsoleState` (in-memory adapters);
  * mounts `console_routes.router` (same routes the driver mounts);
  * serves the SPA from `webui/`.

Run:

    cd agents/supervisor
    bash scripts/run_test_console.sh
    # opens http://127.0.0.1:8001

Adapter logic lives in `files/`, `file_qa/`, `mcp_adapter/`, `sandbox/`,
`multimodal/` — this server does NOT re-implement any of it.
"""

from __future__ import annotations

import sys
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

_supervisor_root = Path(__file__).resolve().parent
if str(_supervisor_root) not in sys.path:
    sys.path.insert(0, str(_supervisor_root))

# Best-effort .env load before any module reads os.getenv so the chat endpoint
# (and any future env-driven adapter) sees MODEL_AGENT_API_KEY / etc. veADK
# does this implicitly inside planner; the test console doesn't import planner.
try:
    from dotenv import load_dotenv

    load_dotenv(_supervisor_root / ".env", override=False)
except ImportError:
    pass

from console_routes import router  # noqa: E402
from console_state import get_state  # noqa: E402
from observability import install_observability  # noqa: E402

WEBUI_DIR = _supervisor_root / "webui"

app = FastAPI(title="ArkClaw Test Console", version="0.2")
install_observability(app, service_name="supervisor-console")
app.include_router(router)

# warm up state so the first request doesn't pay the build cost
get_state()


def _asset_version() -> str:
    """Use the newest mtime among the SPA assets so any code change busts
    the browser cache automatically (no more stale `app.js`)."""
    candidates = [WEBUI_DIR / "app.js", WEBUI_DIR / "styles.css", WEBUI_DIR / "index.html"]
    mtimes = [int(p.stat().st_mtime) for p in candidates if p.exists()]
    return str(max(mtimes)) if mtimes else "0"


@app.get("/", response_class=HTMLResponse)
async def index() -> HTMLResponse:
    index_path = WEBUI_DIR / "index.html"
    if not index_path.exists():
        return HTMLResponse(
            "<h1>ArkClaw Test Console</h1>"
            "<p>UI files missing. Make sure agents/supervisor/webui/index.html exists.</p>",
            status_code=500,
        )
    body = (
        index_path.read_text(encoding="utf-8")
        .replace("__CONSOLE_BASE__", "")
        .replace("__ASSET_VERSION__", _asset_version())
    )
    return HTMLResponse(body)


if WEBUI_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(WEBUI_DIR)), name="static")
