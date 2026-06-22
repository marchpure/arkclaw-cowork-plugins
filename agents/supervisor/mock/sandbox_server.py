"""Local mock Sandbox runner.

Implements the HTTP API our `HTTPSandboxClient` talks to:
  * POST  /jobs                    submit
  * GET   /jobs/{job_id}           status
  * POST  /jobs/{job_id}/cancel    cancel
  * GET   /jobs/{job_id}/artifacts read artifact metadata

Skills are mapped to **local async handlers** so you can iterate without a
real container runtime. Two skills are pre-registered:

  * `echo`         – writes a text artifact under `idriver_workdir`
  * `bash_runner`  – runs a whitelisted bash command via `asyncio.create_subprocess_shell`
                     (DISABLED by default; set ``SANDBOX_ENABLE_BASH=1`` to opt in)

Run:

    cd agents/supervisor
    SANDBOX_IDRIVER_ROOT=/tmp/idriver uvicorn mock.sandbox_server:app --host 127.0.0.1 --port 9100

Pair it with supervisor:

    export SUPERVISOR_ENABLE_SANDBOX=true
    export SUPERVISOR_SANDBOX_BACKEND=http
    export SUPERVISOR_SANDBOX_BASE_URL=http://127.0.0.1:9100
    export SUPERVISOR_SANDBOX_POLICY='{"defaults":{"allow_skills":["echo","bash_runner"],"destructive_skills":["bash_runner"]}}'
"""  # noqa: E501

from __future__ import annotations

import asyncio
import os
import shlex
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from fastapi import Body, FastAPI, HTTPException

app = FastAPI(title="Local Mock Sandbox Runner")

SkillHandler = Callable[["JobRecord"], Awaitable[dict[str, Any]]]


def _idriver_root() -> Path:
    root = Path(os.getenv("SANDBOX_IDRIVER_ROOT") or "/tmp/idriver").resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


@dataclass
class JobRecord:
    job_id: str
    payload: dict[str, Any]
    state: str = "queued"
    exit_code: int | None = None
    message: str = ""
    artifacts: list[dict[str, Any]] = field(default_factory=list)
    logs_tail: list[str] = field(default_factory=list)
    submitted_at: float = field(default_factory=time.time)
    started_at: float | None = None
    completed_at: float | None = None
    task: asyncio.Task | None = None
    cancel_reason: str = ""


JOBS: dict[str, JobRecord] = {}


# ---- Skills --------------------------------------------------------------


async def _echo_skill(job: JobRecord) -> dict[str, Any]:
    inputs = job.payload.get("inputs") or {}
    text = str(inputs.get("text", ""))
    workdir = Path(job.payload.get("idriver_workdir") or "").expanduser().resolve()
    safe_workdir = _normalize_workdir(workdir)
    safe_workdir.mkdir(parents=True, exist_ok=True)
    out = safe_workdir / "echo.txt"
    out.write_text(text, encoding="utf-8")
    return {
        "exit_code": 0,
        "message": f"wrote {out.name} ({len(text)} bytes)",
        "artifacts": [
            {
                "artifact_id": uuid.uuid4().hex,
                "kind": "file",
                "name": "echo.txt",
                "idriver_path": str(out.relative_to(_idriver_root())),
                "size_bytes": len(text.encode("utf-8")),
                "mime_type": "text/plain",
                "metadata": {},
            }
        ],
        "logs_tail": [],
    }


async def _bash_skill(job: JobRecord) -> dict[str, Any]:
    if os.getenv("SANDBOX_ENABLE_BASH", "").lower() not in {"1", "true", "yes"}:
        raise HTTPException(403, detail="bash_runner disabled; set SANDBOX_ENABLE_BASH=1")
    inputs = job.payload.get("inputs") or {}
    cmd = str(inputs.get("cmd") or "").strip()
    if not cmd:
        raise HTTPException(400, detail="bash_runner requires inputs.cmd")
    # Safety net: refuse anything that escapes idriver_workdir.
    forbidden = ("rm /", "rm -rf /", "sudo", ":(){", "mkfs", "dd if=", "shutdown")
    if any(token in cmd for token in forbidden):
        raise HTTPException(400, detail="forbidden command")

    workdir = _normalize_workdir(Path(job.payload.get("idriver_workdir") or "").expanduser().resolve())
    workdir.mkdir(parents=True, exist_ok=True)
    proc = await asyncio.create_subprocess_shell(
        cmd,
        cwd=str(workdir),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    stdout_b, _ = await proc.communicate()
    stdout = stdout_b.decode("utf-8", errors="replace")

    log_path = workdir / "stdout.log"
    log_path.write_text(stdout, encoding="utf-8")

    return {
        "exit_code": proc.returncode,
        "message": f"bash exit={proc.returncode}",
        "artifacts": [
            {
                "artifact_id": uuid.uuid4().hex,
                "kind": "file",
                "name": "stdout.log",
                "idriver_path": str(log_path.relative_to(_idriver_root())),
                "size_bytes": log_path.stat().st_size,
                "mime_type": "text/plain",
                "metadata": {"cmd_preview": shlex.split(cmd)[:1]},
            }
        ],
        "logs_tail": stdout.splitlines()[-20:],
    }


SKILLS: dict[str, SkillHandler] = {
    "echo": _echo_skill,
    "bash_runner": _bash_skill,
}


def _normalize_workdir(workdir: Path) -> Path:
    """Refuse paths that escape SANDBOX_IDRIVER_ROOT."""
    root = _idriver_root()
    try:
        resolved = workdir.resolve()
        resolved.relative_to(root)
        return resolved
    except (ValueError, OSError):
        safe = root / "sandbox" / uuid.uuid4().hex
        return safe


# ---- Job runner ----------------------------------------------------------


async def _run_job(job: JobRecord) -> None:
    handler = SKILLS.get(job.payload.get("skill_id") or "")
    if handler is None:
        job.state = "failed"
        job.exit_code = -1
        job.message = f"unknown skill {job.payload.get('skill_id')!r}"
        job.completed_at = time.time()
        return

    job.state = "running"
    job.started_at = time.time()
    try:
        result = await handler(job)
        if job.cancel_reason:
            return
        job.exit_code = int(result.get("exit_code", 0))
        job.message = str(result.get("message") or "")
        job.artifacts = list(result.get("artifacts") or [])
        job.logs_tail = list(result.get("logs_tail") or [])
        job.state = "completed" if job.exit_code == 0 else "failed"
    except asyncio.CancelledError:
        job.state = "cancelled"
        job.message = job.cancel_reason or "cancelled"
        raise
    except HTTPException as exc:
        job.state = "failed"
        job.exit_code = -1
        job.message = exc.detail
    except Exception as exc:
        job.state = "failed"
        job.exit_code = -1
        job.message = str(exc)
    finally:
        job.completed_at = time.time()


# ---- Routes --------------------------------------------------------------


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/jobs")
async def submit_job(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    if "skill_id" not in payload:
        raise HTTPException(400, detail="skill_id required")
    job = JobRecord(job_id=uuid.uuid4().hex, payload=payload)
    JOBS[job.job_id] = job
    job.task = asyncio.create_task(_run_job(job))
    return {"job_id": job.job_id, "state": job.state}


def _job_to_dict(job: JobRecord) -> dict[str, Any]:
    return {
        "job_id": job.job_id,
        "state": job.state,
        "progress": 1.0 if job.state in {"completed", "failed", "cancelled", "timeout"} else 0.5,
        "exit_code": job.exit_code,
        "message": job.message,
        "started_at": _iso(job.started_at),
        "completed_at": _iso(job.completed_at),
        "artifacts": job.artifacts,
        "logs_tail": job.logs_tail,
    }


def _iso(epoch: float | None) -> str | None:
    if epoch is None:
        return None
    from datetime import datetime, timezone

    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()


@app.get("/jobs/{job_id}")
async def get_job(job_id: str) -> dict[str, Any]:
    job = JOBS.get(job_id)
    if job is None:
        raise HTTPException(404, detail="job not found")
    return _job_to_dict(job)


@app.get("/jobs/{job_id}/artifacts")
async def get_artifacts(job_id: str) -> dict[str, Any]:
    job = JOBS.get(job_id)
    if job is None:
        raise HTTPException(404, detail="job not found")
    return {"artifacts": job.artifacts}


@app.post("/jobs/{job_id}/cancel")
async def cancel_job(job_id: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    job = JOBS.get(job_id)
    if job is None:
        raise HTTPException(404, detail="job not found")
    if job.task is not None and not job.task.done():
        job.cancel_reason = str(payload.get("reason") or "cancelled")
        job.task.cancel()
        try:
            await job.task
        except asyncio.CancelledError:
            pass
    return {"ok": True, "state": job.state}
