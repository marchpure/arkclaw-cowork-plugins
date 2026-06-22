from __future__ import annotations

import asyncio
import json
import unittest
from typing import Any

import httpx

from test_support import install_test_stubs

install_test_stubs()

from sandbox import (  # noqa: E402
    HTTPSandboxClient,
    SandboxJobSpec,
    SandboxJobState,
    SandboxResourceLimits,
    SandboxSubmitError,
)


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _spec() -> SandboxJobSpec:
    return SandboxJobSpec(
        skill_id="bash_runner",
        inputs={"cmd": "echo hi"},
        account_id="acct",
        user_id="alice",
        session_id="sess",
        task_id="task",
        step_id="step",
        trace_id="trace-1",
        idriver_workdir="/idriver/acct/alice",
        resource_limits=SandboxResourceLimits(timeout_seconds=60.0),
    )


def _client_with_handler(handler) -> HTTPSandboxClient:
    def factory():
        return httpx.AsyncClient(
            base_url="http://sandbox.test",
            transport=httpx.MockTransport(handler),
            headers={"Content-Type": "application/json"},
        )

    return HTTPSandboxClient(
        base_url="http://sandbox.test",
        _client_factory=factory,
    )


class HTTPSandboxClientTests(unittest.TestCase):
    def test_submit_sends_payload_and_returns_handle(self):
        captured: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["path"] = request.url.path
            captured["payload"] = json.loads(request.content.decode())
            return httpx.Response(200, json={"job_id": "job-123"})

        client = _client_with_handler(handler)
        handle = _run(client.submit(_spec()))
        self.assertEqual("/jobs", captured["path"])
        self.assertEqual("bash_runner", captured["payload"]["skill_id"])
        self.assertEqual("trace-1", captured["payload"]["trace_id"])
        self.assertEqual("job-123", handle.job_id)
        self.assertEqual("http", handle.backend)

    def test_submit_raises_when_job_id_missing(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={})

        client = _client_with_handler(handler)
        with self.assertRaises(SandboxSubmitError):
            _run(client.submit(_spec()))

    def test_submit_http_error_is_normalized(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(503, text="backend down")

        client = _client_with_handler(handler)
        with self.assertRaises(SandboxSubmitError):
            _run(client.submit(_spec()))

    def test_poll_parses_terminal_status(self):
        def handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual("/jobs/job-123", request.url.path)
            return httpx.Response(
                200,
                json={
                    "state": "completed",
                    "exit_code": 0,
                    "message": "ok",
                    "progress": 1.0,
                    "artifacts": [
                        {"artifact_id": "a1", "name": "out.json", "idriver_path": "/idriver/out.json", "size_bytes": 4},
                    ],
                    "logs_tail": ["hello", "world"],
                },
            )

        client = _client_with_handler(handler)
        handle = (
            _run(
                client.submit(
                    SandboxJobSpec(
                        skill_id="bash_runner",
                        inputs={},
                        account_id="acct",
                        user_id="alice",
                        session_id="s",
                        task_id="t",
                        step_id="st",
                        trace_id="tr",
                        idriver_workdir="/idriver",
                    )
                )
            )
            if False
            else None
        )
        # build handle directly without calling submit (no submit handler in this test)
        from datetime import datetime, timezone

        from sandbox.models import SandboxJobHandle

        handle = SandboxJobHandle(
            job_id="job-123",
            backend="http",
            submitted_at=datetime.now(timezone.utc),
            spec=_spec(),
        )

        status = _run(client.poll(handle))
        self.assertEqual(SandboxJobState.COMPLETED, status.state)
        self.assertEqual(0, status.exit_code)
        self.assertEqual(1, len(status.artifacts))
        self.assertEqual("out.json", status.artifacts[0].name)

    def test_cancel_sends_reason(self):
        captured: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["path"] = request.url.path
            captured["body"] = json.loads(request.content.decode())
            return httpx.Response(200, json={"ok": True})

        client = _client_with_handler(handler)
        from datetime import datetime, timezone

        from sandbox.models import SandboxJobHandle

        handle = SandboxJobHandle(
            job_id="job-9",
            backend="http",
            submitted_at=datetime.now(timezone.utc),
            spec=_spec(),
        )
        _run(client.cancel(handle, reason="timeout"))
        self.assertEqual("/jobs/job-9/cancel", captured["path"])
        self.assertEqual("timeout", captured["body"]["reason"])

    def test_fetch_artifacts_returns_parsed_list(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "artifacts": [
                        {
                            "artifact_id": "x",
                            "name": "report.md",
                            "idriver_path": "/idriver/report.md",
                            "size_bytes": 1024,
                        },
                        "garbage",
                    ]
                },
            )

        client = _client_with_handler(handler)
        from datetime import datetime, timezone

        from sandbox.models import SandboxJobHandle

        handle = SandboxJobHandle(
            job_id="job-1",
            backend="http",
            submitted_at=datetime.now(timezone.utc),
            spec=_spec(),
        )
        artifacts = _run(client.fetch_artifacts(handle))
        self.assertEqual(1, len(artifacts))
        self.assertEqual("report.md", artifacts[0].name)


if __name__ == "__main__":
    unittest.main()
