from __future__ import annotations

import unittest

from test_support import install_test_stubs

install_test_stubs()

# Build state explicitly so multiple test files don't clash.
import console_state  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

console_state._STATE = None  # reset between full test runs

from test_console_server import app  # noqa: E402

HEADERS = {"X-Acct-Id": "acct-demo", "X-User-Id": "alice", "X-Session-Id": "test"}


class ConsoleApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app)

    def test_health_returns_ok(self):
        res = self.client.get("/api/health", headers={**HEADERS, "X-Trace-Id": "trace-test-console"})
        self.assertEqual(200, res.status_code)
        self.assertEqual("ok", res.json()["status"])
        self.assertEqual("trace-test-console", res.headers["X-Trace-Id"])
        self.assertEqual("trace-test-console", res.json()["trace_id"])

    def test_observability_dashboard_returns_sli(self):
        res = self.client.get("/api/observability/dashboard", headers=HEADERS)
        self.assertEqual(200, res.status_code)
        body = res.json()
        self.assertIn("sli", body)
        self.assertIn("success_rate", body["sli"])

    def test_capabilities_lists_demo_entries(self):
        res = self.client.get("/api/capabilities", headers=HEADERS)
        self.assertEqual(200, res.status_code)
        body = res.json()
        names = {c["name"] for c in body["capabilities"]}
        self.assertIn("demo.echo", names)
        self.assertIn("file_qa", names)
        self.assertIn("multimodal", names)
        # ai_search is registered for planner visibility but has no real
        # adapter wired up — the UI uses `available` to disable it.
        wired = set(body["wired_types"])
        self.assertEqual({"mcp", "skills_sandbox", "file_qa", "multimodal"}, wired)
        by_name = {c["name"]: c for c in body["capabilities"]}
        self.assertFalse(by_name["ai_search"]["available"])
        self.assertTrue(by_name["demo.echo"]["available"])

    def test_upload_then_file_qa_returns_citation(self):
        upload = self.client.post(
            "/api/files/upload",
            headers=HEADERS,
            files={"file": ("note.md", b"# Policy\n\nNet 30 days payment terms.", "text/markdown")},
        )
        self.assertEqual(200, upload.status_code, upload.text)
        file_id = upload.json()["file"]["file_id"]

        listed = self.client.get("/api/files", headers=HEADERS)
        ids = {f["file_id"] for f in listed.json()["files"]}
        self.assertIn(file_id, ids)

        run = self.client.post(
            "/api/adapter/run",
            headers=HEADERS,
            json={
                "capability_type": "file_qa",
                "capability_name": "file_qa",
                "prompt": "payment terms",
                "metadata": {
                    "mode": "explicit_files",
                    "file_ids": [file_id],
                    "question": "payment terms",
                },
            },
        )
        self.assertEqual(200, run.status_code, run.text)
        result = run.json()["result"]
        self.assertEqual("completed", result["state"])
        self.assertGreaterEqual(len(result["metadata"]["citations"]), 1)

    def test_adapter_run_mcp_demo_echo(self):
        run = self.client.post(
            "/api/adapter/run",
            headers=HEADERS,
            json={
                "capability_type": "mcp",
                "capability_name": "demo.echo",
                "prompt": "ping",
                "metadata": {"arguments": {"text": "pong"}},
            },
        )
        self.assertEqual(200, run.status_code, run.text)
        body = run.json()
        self.assertEqual("completed", body["result"]["state"])
        self.assertEqual("pong", body["result"]["result"])

    def test_adapter_run_rejects_unknown_capability_type(self):
        run = self.client.post(
            "/api/adapter/run",
            headers=HEADERS,
            json={"capability_type": "nonexistent", "prompt": "x"},
        )
        self.assertEqual(404, run.status_code)

    def test_delete_file_removes_from_list(self):
        upload = self.client.post(
            "/api/files/upload",
            headers=HEADERS,
            files={"file": ("temp.txt", b"hello", "text/plain")},
        )
        file_id = upload.json()["file"]["file_id"]
        deleted = self.client.delete(f"/api/files/{file_id}", headers=HEADERS)
        self.assertEqual(200, deleted.status_code)
        listed = self.client.get("/api/files", headers=HEADERS)
        ids = {f["file_id"] for f in listed.json()["files"]}
        self.assertNotIn(file_id, ids)

    def test_index_serves_html_shell(self):
        res = self.client.get("/")
        self.assertEqual(200, res.status_code)
        self.assertIn("ArkClaw", res.text)
        # placeholder should be substituted (empty for standalone)
        self.assertNotIn("__CONSOLE_BASE__", res.text)


class DemoSeedSmokeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app)
        # use a fresh identity per test so seed counts are predictable
        self.headers = {
            "X-Acct-Id": "acct-seed-smoke",
            "X-User-Id": "alice",
            "X-Session-Id": "test",
        }

    def test_seed_creates_four_indexed_files(self):
        res = self.client.post("/api/demo/seed", headers=self.headers)
        self.assertEqual(200, res.status_code, res.text)
        created = res.json()["created"]
        self.assertEqual(4, len(created))
        names = {f["name"] for f in created}
        self.assertEqual(
            {
                "supplier_contract.md",
                "project_notes.txt",
                "release_notes_v3_2.md",
                "revenue_chart_q1.png",
            },
            names,
        )
        # All four should be registered: md / txt by PlainText+Markdown
        # parsers, release notes the same, the chart PNG by
        # image_ocr_parser if installed (else parse_failed but still
        # listed). Image PNG must be ≥14px on both dimensions so a
        # downstream vision call wouldn't be rejected by ARK.
        listed = self.client.get("/api/files", headers=self.headers)
        ids = {f["file_id"] for f in listed.json()["files"]}
        for f in created:
            self.assertIn(f["file_id"], ids)
        png = next(f for f in created if f["name"] == "revenue_chart_q1.png")
        self.assertGreater(png["size_bytes"], 200)  # not the old 1x1 PNG

    def test_smoke_runs_each_wired_adapter(self):
        # Seed first so file_qa / multimodal have something to bind to.
        self.client.post("/api/demo/seed", headers=self.headers)
        res = self.client.post("/api/demo/smoke", headers=self.headers)
        self.assertEqual(200, res.status_code, res.text)
        results = res.json()["results"]
        labels = [r["label"] for r in results]
        self.assertEqual(4, len(labels))
        self.assertTrue(any(l.startswith("MCP") for l in labels))  # noqa: E741
        self.assertTrue(any(l.startswith("Sandbox") for l in labels))  # noqa: E741
        self.assertTrue(any(l.startswith("FileQA") for l in labels))  # noqa: E741
        self.assertTrue(any(l.startswith("Multimodal") for l in labels))  # noqa: E741
        # MCP and Sandbox should always succeed since they don't depend on
        # user uploads.
        mcp = next(r for r in results if r["label"].startswith("MCP"))
        sandbox = next(r for r in results if r["label"].startswith("Sandbox"))
        self.assertEqual("completed", mcp["state"])
        self.assertEqual("completed", sandbox["state"])

    def test_smoke_skips_gracefully_without_seed(self):
        # Different identity → no files uploaded yet
        bare = {
            "X-Acct-Id": "acct-bare",
            "X-User-Id": "alice",
            "X-Session-Id": "test",
        }
        res = self.client.post("/api/demo/smoke", headers=bare)
        self.assertEqual(200, res.status_code)
        results = res.json()["results"]
        skipped = [r for r in results if "skipped" in r]
        # FileQA + Multimodal need files; both should be marked skipped
        self.assertEqual(2, len(skipped))


if __name__ == "__main__":
    unittest.main()
