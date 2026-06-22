import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from test_support import install_test_stubs

install_test_stubs()

from storage.sqlite_store import LocalSQLiteStore  # noqa: E402


class LocalSQLiteStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.tmpdir.name) / "supervisor.db")
        self.store = LocalSQLiteStore(self.db_path)
        self.store.init_schema()

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_init_schema_creates_minimal_product_tables(self):
        tables = set(self.store.table_names())

        self.assertIn("tenants", tables)
        self.assertIn("users", tables)
        self.assertIn("capabilities", tables)
        self.assertIn("tenant_capabilities", tables)
        self.assertIn("intent_events", tables)
        # Console-chat persistence (migration 0002) — used by the test
        # console to survive process restarts. ADK runtime tables are still
        # excluded; chat history is a product-level concept here.
        self.assertIn("chat_threads", tables)
        self.assertIn("chat_messages", tables)
        self.assertIn("chat_projects", tables)
        self.assertIn("chat_shares", tables)
        self.assertNotIn("conversations", tables)
        self.assertNotIn("messages", tables)
        self.assertNotIn("tasks", tables)
        self.assertNotIn("task_steps", tables)
        self.assertNotIn("task_events", tables)
        self.assertNotIn("files", tables)
        self.assertNotIn("artifacts", tables)
        self.assertTrue(self.store.schema_path().endswith("storage/schema.sql"))
        self.assertTrue(
            any(path.endswith("0001_arkclaw_lite_minimal_product_schema.sql") for path in self.store.migration_paths())
        )
        self.assertEqual(
            [
                "arkclaw_lite_minimal_product_schema",
                "console_chat_threads",
                "session_context_checkpoints",
            ],
            [migration["name"] for migration in self.store.applied_migrations()],
        )

    def test_apply_migrations_is_idempotent(self):
        db_path = str(Path(self.tmpdir.name) / "migration-runner.db")
        store = LocalSQLiteStore(db_path)

        first = store.apply_migrations()
        second = store.apply_migrations()

        self.assertEqual([1, 2, 3], [item["version"] for item in first])
        self.assertEqual([], second)
        self.assertIn("intent_events", set(store.table_names()))
        self.assertIn("chat_threads", set(store.table_names()))
        # Migration 0003 — derived compaction store. Compaction is an
        # additive optimization layer; raw chat_messages stay authoritative.
        self.assertIn("session_context_checkpoints", set(store.table_names()))
        self.assertEqual(
            [
                "arkclaw_lite_minimal_product_schema",
                "console_chat_threads",
                "session_context_checkpoints",
            ],
            [migration["name"] for migration in store.applied_migrations()],
        )

    def test_adk_session_schema_can_be_created_for_local_inspection(self):
        self.store.init_adk_session_schema()
        tables = set(self.store.table_names())

        self.assertIn("sessions", tables)
        self.assertIn("events", tables)
        self.assertIn("app_states", tables)
        self.assertIn("user_states", tables)
        self.assertTrue(self.store.adk_session_schema_path().endswith("storage/adk_session_schema.sqlite.sql"))

    def test_tenant_capability_and_intent_lifecycle(self):
        self.store.ensure_tenant_user(
            account_id="account-1",
            user_id="user-1",
            tenant_name="Demo Tenant",
            display_name="Demo User",
        )
        self.store.upsert_capability(
            name="ai_search",
            capability_type="ai_search",
            description="AI search",
            source="builtin",
        )
        self.store.enable_tenant_capability(
            account_id="account-1",
            capability_name="ai_search",
        )
        intent_event_id = self.store.record_intent_event(
            account_id="account-1",
            user_id="user-1",
            adk_app_name="superagent",
            adk_session_id="session-1",
            adk_event_id="event-1",
            query_text="搜索今天的 AI 新闻",
            decision={"intent_type": "search"},
            grounding={
                "status": "allowed",
                "allowed_capabilities": [{"name": "ai_search", "type": "ai_search"}],
            },
        )

        with self.store.connect() as conn:
            capability = conn.execute(
                "SELECT enabled FROM tenant_capabilities WHERE account_id = ? AND capability_name = ?",
                ("account-1", "ai_search"),
            ).fetchone()
            intent = conn.execute(
                """
                SELECT decision_json, status, adk_app_name, adk_session_id, adk_event_id
                FROM intent_events
                WHERE intent_event_id = ?
                """,
                (intent_event_id,),
            ).fetchone()

        self.assertEqual(1, capability["enabled"])
        self.assertEqual("allowed", intent["status"])
        self.assertEqual("search", json.loads(intent["decision_json"])["intent_type"])
        self.assertEqual("superagent", intent["adk_app_name"])
        self.assertEqual("session-1", intent["adk_session_id"])
        self.assertEqual("event-1", intent["adk_event_id"])

    def test_foreign_keys_are_enforced(self):
        self.store.upsert_capability(
            name="ai_search",
            capability_type="ai_search",
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.enable_tenant_capability(
                account_id="missing-account",
                capability_name="ai_search",
            )

    def test_tenant_capabilities_and_intents_are_isolated_by_account_id(self):
        self.store.ensure_tenant_user(
            account_id="account-a",
            user_id="user-1",
            tenant_name="Tenant A",
            display_name="User A",
        )
        self.store.ensure_tenant_user(
            account_id="account-b",
            user_id="user-1",
            tenant_name="Tenant B",
            display_name="User B",
        )
        self.store.upsert_capability(name="ai_search", capability_type="ai_search")
        self.store.upsert_capability(name="crm_mcp", capability_type="mcp")
        self.store.enable_tenant_capability(
            account_id="account-a",
            capability_name="crm_mcp",
        )
        self.store.enable_tenant_capability(
            account_id="account-b",
            capability_name="ai_search",
        )
        intent_a = self.store.record_intent_event(
            account_id="account-a",
            user_id="user-1",
            query_text="查客户合同",
            decision={"intent_type": "plan"},
            grounding={"status": "allowed"},
        )
        intent_b = self.store.record_intent_event(
            account_id="account-b",
            user_id="user-1",
            query_text="搜索行业新闻",
            decision={"intent_type": "search"},
            grounding={"status": "allowed"},
        )

        with self.store.connect() as conn:
            account_a_caps = conn.execute(
                "SELECT capability_name FROM tenant_capabilities WHERE account_id = ?",
                ("account-a",),
            ).fetchall()
            account_b_caps = conn.execute(
                "SELECT capability_name FROM tenant_capabilities WHERE account_id = ?",
                ("account-b",),
            ).fetchall()
            account_a_intents = conn.execute(
                "SELECT intent_event_id FROM intent_events WHERE account_id = ?",
                ("account-a",),
            ).fetchall()
            account_b_intents = conn.execute(
                "SELECT intent_event_id FROM intent_events WHERE account_id = ?",
                ("account-b",),
            ).fetchall()

        self.assertEqual(["crm_mcp"], [row["capability_name"] for row in account_a_caps])
        self.assertEqual(["ai_search"], [row["capability_name"] for row in account_b_caps])
        self.assertEqual([intent_a], [row["intent_event_id"] for row in account_a_intents])
        self.assertEqual([intent_b], [row["intent_event_id"] for row in account_b_intents])


if __name__ == "__main__":
    unittest.main()
