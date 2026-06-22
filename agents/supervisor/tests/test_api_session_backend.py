import importlib
import unittest
from unittest.mock import patch

import httpx
from google.adk.events import Event
from google.adk.sessions import InMemorySessionService
from google.adk.sessions.base_session_service import GetSessionConfig

from test_support import install_test_stubs

install_test_stubs()

ApiSessionService = importlib.import_module("memory.api_session_service").ApiSessionService
ShortTermMemory = importlib.import_module("memory.short_term_memory").ShortTermMemory
session_server = importlib.import_module("mock.session_server")


class ApiSessionBackendTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        session_server.session_service = InMemorySessionService()
        transport = httpx.ASGITransport(app=session_server.app)
        self.service = ApiSessionService(
            base_url="http://session-server.test",
            transport=transport,
        )

    async def asyncTearDown(self):
        await self.service.close()

    async def test_session_lifecycle(self):
        created = await self.service.create_session(
            app_name="superagent",
            user_id="user-1",
            session_id="session-1",
            state={"taskId": "task-1"},
        )

        self.assertEqual("session-1", created.id)
        self.assertEqual({"taskId": "task-1"}, created.state)

        fetched = await self.service.get_session(
            app_name="superagent",
            user_id="user-1",
            session_id="session-1",
        )
        self.assertIsNotNone(fetched)
        self.assertEqual("session-1", fetched.id)

        listed = await self.service.list_sessions(app_name="superagent", user_id="user-1")
        self.assertEqual(["session-1"], [session.id for session in listed.sessions])
        self.assertEqual([], listed.sessions[0].events)

        await self.service.delete_session(
            app_name="superagent",
            user_id="user-1",
            session_id="session-1",
        )
        deleted = await self.service.get_session(
            app_name="superagent",
            user_id="user-1",
            session_id="session-1",
        )
        self.assertIsNone(deleted)

    async def test_append_event_persists_remote_and_updates_local_session(self):
        session = await self.service.create_session(
            app_name="superagent",
            user_id="user-1",
            session_id="session-1",
        )
        event = Event(author="user", invocation_id="invocation-1")

        saved_event = await self.service.append_event(session=session, event=event)

        self.assertEqual(saved_event.id, session.events[0].id)
        fetched = await self.service.get_session(
            app_name="superagent",
            user_id="user-1",
            session_id="session-1",
            config=GetSessionConfig(num_recent_events=1),
        )
        self.assertEqual([saved_event.id], [event.id for event in fetched.events])

    async def test_reuses_async_client_until_closed(self):
        await self.service.create_session(
            app_name="superagent",
            user_id="user-1",
            session_id="session-1",
        )
        first_client = self.service._client

        await self.service.list_sessions(app_name="superagent", user_id="user-1")

        self.assertIs(first_client, self.service._client)
        await self.service.close()
        self.assertIsNone(self.service._client)

    def test_pool_and_timeout_can_be_configured_from_environment(self):
        env = {
            "SUPERVISOR_API_SESSION_TIMEOUT": "11",
            "SUPERVISOR_API_SESSION_CONNECT_TIMEOUT": "3",
            "SUPERVISOR_API_SESSION_READ_TIMEOUT": "7",
            "SUPERVISOR_API_SESSION_WRITE_TIMEOUT": "5",
            "SUPERVISOR_API_SESSION_POOL_TIMEOUT": "2",
            "SUPERVISOR_API_SESSION_MAX_CONNECTIONS": "88",
            "SUPERVISOR_API_SESSION_MAX_KEEPALIVE_CONNECTIONS": "17",
            "SUPERVISOR_API_SESSION_KEEPALIVE_EXPIRY": "13",
        }

        with patch.dict("os.environ", env):
            service = ApiSessionService(base_url="http://session-server.test")

        self.assertEqual(3.0, service.timeout.connect)
        self.assertEqual(7.0, service.timeout.read)
        self.assertEqual(5.0, service.timeout.write)
        self.assertEqual(2.0, service.timeout.pool)
        self.assertEqual(88, service.limits.max_connections)
        self.assertEqual(17, service.limits.max_keepalive_connections)
        self.assertEqual(13.0, service.limits.keepalive_expiry)


class ShortTermMemoryApiBackendTest(unittest.TestCase):
    def test_api_backend_uses_api_session_service(self):
        memory = ShortTermMemory(
            backend="api",
            backend_configs={
                "base_url": "http://session-server.test",
                "transport": httpx.ASGITransport(app=session_server.app),
            },
        )

        self.assertIsInstance(memory.session_service, ApiSessionService)

    def test_api_backend_passes_pool_config_to_session_service(self):
        memory = ShortTermMemory(
            backend="api",
            backend_configs={
                "base_url": "http://session-server.test",
                "transport": httpx.ASGITransport(app=session_server.app),
                "max_connections": 9,
                "max_keepalive_connections": 4,
                "keepalive_expiry": 12,
                "timeout": 6,
            },
        )

        self.assertEqual(9, memory.session_service.limits.max_connections)
        self.assertEqual(4, memory.session_service.limits.max_keepalive_connections)
        self.assertEqual(12, memory.session_service.limits.keepalive_expiry)
        self.assertEqual(6, memory.session_service.timeout)


class MockSessionServerPostgreSqlConfigTest(unittest.TestCase):
    def test_build_postgresql_db_url_uses_direct_db_config(self):
        env = {
            "SESSION_SERVER_POSTGRESQL_HOST": "postgres.example.test",
            "SESSION_SERVER_POSTGRESQL_PORT": "15432",
            "SESSION_SERVER_POSTGRESQL_USER": "user@example",
            "SESSION_SERVER_POSTGRESQL_PASSWORD": "p@ss:word",
            "SESSION_SERVER_POSTGRESQL_DATABASE": "adk_sessions",
        }

        with patch.dict("os.environ", env, clear=True):
            db_url = session_server.build_postgresql_db_url()

        self.assertEqual(
            "postgresql://user%40example:p%40ss%3Aword@postgres.example.test:15432/adk_sessions",
            db_url,
        )

    def test_build_postgresql_db_url_prefers_explicit_url(self):
        with patch.dict(
            "os.environ",
            {
                "SESSION_SERVER_POSTGRESQL_DB_URL": ("postgresql+asyncpg://u:p@host:5432/db"),
            },
            clear=True,
        ):
            db_url = session_server.build_postgresql_db_url()

        self.assertEqual("postgresql://u:p@host:5432/db", db_url)

    def test_build_postgresql_session_service_uses_direct_sql_service(self):
        with patch.dict(
            "os.environ",
            {"SESSION_SERVER_POSTGRESQL_DB_URL": "postgresql://u:p@host:5432/db"},
            clear=True,
        ):
            service = session_server.build_postgresql_session_service()

        self.assertIsInstance(service, session_server.DirectPostgreSqlSessionService)


if __name__ == "__main__":
    unittest.main()
