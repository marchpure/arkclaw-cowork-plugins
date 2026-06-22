from __future__ import annotations

import asyncio
import json
import unittest
from typing import Any

from test_support import install_test_stubs

install_test_stubs()

from sandbox import (  # noqa: E402
    InMemorySandboxClient,
    SandboxAdapter,
    SandboxAdapterRequest,
    SandboxArtifact,
    SandboxJobSpec,
    SandboxPolicy,
    SandboxResourceLimits,
)


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _spec(
    *,
    skill_id: str = "bash_runner",
    account_id: str = "acct",
    user_id: str = "alice",
    destructive: bool = False,
    expected_artifacts: tuple[str, ...] = (),
    timeout_seconds: float = 1.0,
    inputs: dict[str, Any] | None = None,
) -> SandboxJobSpec:
    return SandboxJobSpec(
        skill_id=skill_id,
        inputs=inputs or {},
        account_id=account_id,
        user_id=user_id,
        session_id="session-1",
        task_id="task-1",
        step_id="step-1",
        trace_id="trace-1",
        idriver_workdir=f"/idriver/{account_id}/{user_id}",
        destructive=destructive,
        expected_artifacts=expected_artifacts,
        resource_limits=SandboxResourceLimits(timeout_seconds=timeout_seconds),
    )


def _policy(allow=("bash_runner",), destructive=()) -> SandboxPolicy:
    return SandboxPolicy.from_dict(
        {
            "defaults": {
                "allow_skills": list(allow),
                "destructive_skills": list(destructive),
            }
        }
    )


class SandboxPolicyTests(unittest.TestCase):
    def test_default_deny(self):
        policy = SandboxPolicy()
        client = InMemorySandboxClient()
        adapter = SandboxAdapter(client=client, policy=policy)
        result = _run(adapter.execute(SandboxAdapterRequest(spec=_spec())))
        self.assertEqual("failed", result["state"])
        self.assertEqual("SandboxPermissionDenied", result["metadata"]["error_class"])

    def test_user_override_can_unlock_skills(self):
        policy = SandboxPolicy.from_dict(
            {
                "defaults": {"allow_skills": []},
                "user_overrides": [
                    {"account_id": "acct", "user_id": "alice", "allow_skills": ["bash_runner"]},
                ],
            }
        )
        client = InMemorySandboxClient()

        async def handler(_spec):
            return 0, "ok", []

        client.register("bash_runner", handler)
        adapter = SandboxAdapter(client=client, policy=policy)
        result = _run(adapter.execute(SandboxAdapterRequest(spec=_spec())))
        self.assertEqual("completed", result["state"])

    def test_account_isolation_denies_other_account(self):
        policy = SandboxPolicy.from_dict(
            {
                "accounts": {
                    "acct-a": {"allow_skills": ["bash_runner"]},
                }
            }
        )
        client = InMemorySandboxClient()

        async def handler(_spec):
            return 0, "ok", []

        client.register("bash_runner", handler)
        adapter = SandboxAdapter(client=client, policy=policy)

        denied = _run(adapter.execute(SandboxAdapterRequest(spec=_spec(account_id="acct-b"))))
        self.assertEqual("failed", denied["state"])
        self.assertEqual("SandboxPermissionDenied", denied["metadata"]["error_class"])

        allowed = _run(adapter.execute(SandboxAdapterRequest(spec=_spec(account_id="acct-a"))))
        self.assertEqual("completed", allowed["state"])


class SandboxLifecycleTests(unittest.TestCase):
    def test_happy_path_returns_artifacts(self):
        client = InMemorySandboxClient()

        async def handler(spec: SandboxJobSpec):
            return (
                0,
                "done",
                [
                    SandboxArtifact(
                        artifact_id="a1",
                        kind="file",
                        name="report.md",
                        idriver_path=f"{spec.idriver_workdir}/report.md",
                        size_bytes=128,
                        sha256="deadbeef",
                    )
                ],
            )

        client.register("bash_runner", handler)
        adapter = SandboxAdapter(client=client, policy=_policy())
        result = _run(adapter.execute(SandboxAdapterRequest(spec=_spec(expected_artifacts=("report.md",)))))
        self.assertEqual("completed", result["state"])
        self.assertEqual("done", result["result"])
        artifacts = json.loads(result["artifacts"])
        self.assertEqual(1, len(artifacts))
        self.assertEqual("report.md", artifacts[0]["name"])

    def test_failed_job_maps_to_failed_state(self):
        client = InMemorySandboxClient()

        async def handler(_spec):
            return 1, "exit 1", []

        client.register("bash_runner", handler)
        adapter = SandboxAdapter(client=client, policy=_policy())
        result = _run(adapter.execute(SandboxAdapterRequest(spec=_spec())))
        self.assertEqual("failed", result["state"])
        self.assertEqual("SandboxJobFailed", result["metadata"]["error_class"])

    def test_missing_expected_artifact_fails(self):
        client = InMemorySandboxClient()

        async def handler(_spec):
            return 0, "ok", []

        client.register("bash_runner", handler)
        adapter = SandboxAdapter(client=client, policy=_policy())
        result = _run(adapter.execute(SandboxAdapterRequest(spec=_spec(expected_artifacts=("report.md",)))))
        self.assertEqual("failed", result["state"])
        self.assertEqual("SandboxArtifactMissing", result["metadata"]["error_class"])

    def test_timeout_cancels_job(self):
        client = InMemorySandboxClient()

        async def handler(_spec):
            await asyncio.sleep(2)
            return 0, "ok", []

        client.register("bash_runner", handler)
        adapter = SandboxAdapter(
            client=client,
            policy=_policy(),
            poll_min_seconds=0.01,
            poll_max_seconds=0.05,
        )
        result = _run(adapter.execute(SandboxAdapterRequest(spec=_spec(timeout_seconds=0.1))))
        self.assertEqual("failed", result["state"])
        self.assertEqual("SandboxTimeout", result["metadata"]["error_class"])

    def test_submit_error_when_skill_handler_missing(self):
        client = InMemorySandboxClient()
        adapter = SandboxAdapter(client=client, policy=_policy())
        result = _run(adapter.execute(SandboxAdapterRequest(spec=_spec())))
        self.assertEqual("failed", result["state"])
        self.assertEqual("SandboxSubmitError", result["metadata"]["error_class"])


class SandboxApprovalTests(unittest.TestCase):
    def test_destructive_requires_approval(self):
        client = InMemorySandboxClient()

        async def handler(_spec):
            return 0, "ok", []

        client.register("bash_runner", handler)
        policy = _policy(destructive=("bash_runner",))
        adapter = SandboxAdapter(
            client=client,
            policy=policy,
            approval_checker=lambda spec: asyncio.sleep(0, result=False),
        )
        result = _run(adapter.execute(SandboxAdapterRequest(spec=_spec())))
        self.assertEqual("failed", result["state"])
        self.assertEqual("SandboxPermissionDenied", result["metadata"]["error_class"])

    def test_destructive_approved_runs(self):
        client = InMemorySandboxClient()

        async def handler(_spec):
            return 0, "ok", []

        client.register("bash_runner", handler)
        policy = _policy(destructive=("bash_runner",))
        adapter = SandboxAdapter(
            client=client,
            policy=policy,
            approval_checker=lambda spec: asyncio.sleep(0, result=True),
        )
        result = _run(adapter.execute(SandboxAdapterRequest(spec=_spec())))
        self.assertEqual("completed", result["state"])


class SandboxAuditTests(unittest.TestCase):
    def test_audit_emits_submission_and_terminal_transition(self):
        events: list[dict[str, Any]] = []

        async def audit(payload):
            events.append(payload)

        client = InMemorySandboxClient()

        async def handler(_spec):
            return 0, "ok", []

        client.register("bash_runner", handler)
        adapter = SandboxAdapter(
            client=client,
            policy=_policy(),
            audit_sink=audit,
        )
        _run(adapter.execute(SandboxAdapterRequest(spec=_spec())))
        statuses = {e["status"] for e in events}
        self.assertIn("submitted", statuses)
        self.assertTrue(any(s.startswith("transition:") for s in statuses))


if __name__ == "__main__":
    unittest.main()
