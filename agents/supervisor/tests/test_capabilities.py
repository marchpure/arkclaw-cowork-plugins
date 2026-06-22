import importlib
import os
import unittest
from unittest.mock import patch

from test_support import install_test_stubs

install_test_stubs()

build_superagent_capabilities = importlib.import_module("capabilities").build_superagent_capabilities


class FakeLongTermMemory:
    def __init__(self, backend="local", app_name="", index="", backend_config=None, user_id=""):
        self.backend = backend
        self.app_name = app_name
        self.index = index or app_name
        self.backend_config = backend_config or {}
        self.user_id = user_id


class FakeKnowledgeBase:
    def __init__(
        self,
        backend="local",
        app_name="",
        index="",
        backend_config=None,
        enable_profile=False,
        query_with_user_profile=False,
    ):
        self.backend = backend
        self.app_name = app_name
        self.index = index or app_name
        self.backend_config = backend_config or {}
        self.enable_profile = enable_profile
        self.query_with_user_profile = query_with_user_profile


class SupervisorCapabilitiesTest(unittest.TestCase):
    def setUp(self):
        self._old_env = os.environ.copy()
        for key in list(os.environ):
            if key.startswith("SUPERVISOR_"):
                os.environ.pop(key, None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._old_env)

    def test_build_superagent_capabilities_uses_viking_and_skills_sandbox_by_default(self):
        os.environ.pop("SUPERVISOR_ENABLE_MEMORY", None)
        os.environ.pop("SUPERVISOR_ENABLE_KNOWLEDGEBASE", None)
        os.environ.pop("SUPERVISOR_SKILLS_DIRS", None)

        with (
            patch("capabilities.LongTermMemory", FakeLongTermMemory),
            patch("capabilities.KnowledgeBase", FakeKnowledgeBase),
        ):
            capabilities = build_superagent_capabilities()

        self.assertEqual("superagent", capabilities.app_name)
        self.assertEqual("postgresql", capabilities.short_term_memory.backend)
        self.assertIsNotNone(capabilities.long_term_memory)
        self.assertEqual("viking", capabilities.long_term_memory.backend)
        self.assertIsNotNone(capabilities.knowledgebase)
        self.assertEqual("viking", capabilities.knowledgebase.backend)
        self.assertEqual("skills_sandbox", capabilities.skills_mode)
        self.assertTrue(capabilities.auto_save_session)
        self.assertEqual(
            ["web_search", "execute_skills"],
            [tool.__name__ for tool in capabilities.builtin_tools],
        )
        self.assertTrue(any(path.endswith("agents/supervisor/skills") for path in capabilities.skills))

    def test_build_superagent_capabilities_honors_env_overrides(self):
        os.environ["SUPERVISOR_APP_NAME"] = "superagent-dev"
        os.environ["SUPERVISOR_SESSION_BACKEND"] = "sqlite"
        os.environ["SUPERVISOR_SESSION_SQLITE_PATH"] = "/tmp/test-superagent-session.db"
        os.environ["SUPERVISOR_MEMORY_INDEX"] = "memory-index"
        os.environ["SUPERVISOR_KNOWLEDGE_INDEX"] = "knowledge-index"
        os.environ["SUPERVISOR_SKILLS_DIRS"] = "/tmp/skills-a,/tmp/skills-b"
        os.environ["SUPERVISOR_AUTO_SAVE_SESSION"] = "false"
        os.environ["SUPERVISOR_ENABLE_DYNAMIC_LOAD_SKILLS"] = "true"
        os.environ["SUPERVISOR_ENABLE_SKILLS_CHECKLIST"] = "true"

        with (
            patch("capabilities.LongTermMemory", FakeLongTermMemory),
            patch("capabilities.KnowledgeBase", FakeKnowledgeBase),
        ):
            capabilities = build_superagent_capabilities()

        self.assertEqual("superagent-dev", capabilities.app_name)
        self.assertEqual("sqlite", capabilities.short_term_memory.backend)
        self.assertEqual("/tmp/test-superagent-session.db", capabilities.short_term_memory.local_database_path)
        self.assertEqual("memory-index", capabilities.long_term_memory.index)
        self.assertEqual("knowledge-index", capabilities.knowledgebase.index)
        self.assertIn("/tmp/skills-a", capabilities.skills)
        self.assertIn("/tmp/skills-b", capabilities.skills)
        self.assertEqual(
            ["web_search", "execute_skills"],
            [tool.__name__ for tool in capabilities.builtin_tools],
        )
        self.assertFalse(capabilities.auto_save_session)
        self.assertTrue(capabilities.enable_dynamic_load_skills)
        self.assertTrue(capabilities.enable_skills_checklist)

    def test_local_run_code_is_opt_in_only(self):
        os.environ["SUPERVISOR_ENABLE_LOCAL_RUN_CODE"] = "true"

        with (
            patch("capabilities.LongTermMemory", FakeLongTermMemory),
            patch("capabilities.KnowledgeBase", FakeKnowledgeBase),
        ):
            capabilities = build_superagent_capabilities()

        self.assertEqual(
            ["web_search", "execute_skills", "run_code"],
            [tool.__name__ for tool in capabilities.builtin_tools],
        )

    def test_build_superagent_capabilities_supports_api_session_backend_config(self):
        os.environ["SUPERVISOR_SESSION_BACKEND"] = "api"
        os.environ["SUPERVISOR_SESSION_BACKEND_CONFIG"] = (
            '{"base_url":"http://session-server.test","max_connections":12,"max_keepalive_connections":5,"timeout":8}'
        )

        with (
            patch("capabilities.LongTermMemory", FakeLongTermMemory),
            patch("capabilities.KnowledgeBase", FakeKnowledgeBase),
        ):
            capabilities = build_superagent_capabilities()

        self.assertEqual("api", capabilities.short_term_memory.backend)
        session_service = capabilities.short_term_memory.session_service
        self.assertEqual(12, session_service.limits.max_connections)
        self.assertEqual(5, session_service.limits.max_keepalive_connections)
        self.assertEqual(8, session_service.timeout)

    def test_long_term_memory_is_scoped_by_account_id(self):
        os.environ["SUPERVISOR_MEMORY_INDEX"] = "memory-index"
        os.environ["SUPERVISOR_MEMORY_TENANT_ISOLATION"] = "per_account_index"

        with (
            patch("capabilities.LongTermMemory", FakeLongTermMemory),
            patch("capabilities.KnowledgeBase", FakeKnowledgeBase),
        ):
            capabilities = build_superagent_capabilities()

        account_a_memory = capabilities.long_term_memory_for_account("account-a")
        account_b_memory = capabilities.long_term_memory_for_account("account-b")

        self.assertEqual("memory-index", capabilities.long_term_memory.index)
        self.assertEqual("memory-index__acct_account-a", account_a_memory.index)
        self.assertEqual("memory-index__acct_account-b", account_b_memory.index)
        self.assertIsNot(account_a_memory, account_b_memory)

    def test_long_term_memory_can_use_shared_mode_for_legacy_deployments(self):
        os.environ["SUPERVISOR_MEMORY_INDEX"] = "memory-index"
        os.environ["SUPERVISOR_MEMORY_TENANT_ISOLATION"] = "shared"

        with (
            patch("capabilities.LongTermMemory", FakeLongTermMemory),
            patch("capabilities.KnowledgeBase", FakeKnowledgeBase),
        ):
            capabilities = build_superagent_capabilities()

        account_a_memory = capabilities.long_term_memory_for_account("account-a")
        account_b_memory = capabilities.long_term_memory_for_account("account-b")

        self.assertEqual("memory-index", account_a_memory.index)
        self.assertIs(account_a_memory, account_b_memory)


if __name__ == "__main__":
    unittest.main()
