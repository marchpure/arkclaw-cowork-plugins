import importlib
import unittest
from unittest.mock import patch

from test_support import install_test_stubs

install_test_stubs()

driver_module = importlib.import_module("driver.driver")
CreateTaskRequest = driver_module.CreateTaskRequest
DriverServer = driver_module.DriverServer
RegisterTaskNotificationRequest = driver_module.RegisterTaskNotificationRequest
RunTaskRequest = driver_module.RunTaskRequest
SubmitRequest = driver_module.SubmitRequest
TaskNotificationConfig = driver_module.TaskNotificationConfig
TaskStatusResult = driver_module.TaskStatusResult
_build_adk_request = driver_module._build_adk_request
_get_allow_origins = driver_module._get_allow_origins
_get_resource_ids = driver_module._get_resource_ids
_get_server_host = driver_module._get_server_host
_get_server_port = driver_module._get_server_port
_normalize_notify_on = driver_module._normalize_notify_on
_select_submit_mode = driver_module._select_submit_mode
_validate_callback_url = driver_module._validate_callback_url
account_module = importlib.import_module("account")
TenantAccessError = account_module.TenantAccessError
resolve_tenant_identity = account_module.resolve_tenant_identity
validate_account_id = account_module.validate_account_id
intent_schemas_module = importlib.import_module("intent.schemas")
GroundedIntent = intent_schemas_module.GroundedIntent
GroundingStatus = intent_schemas_module.GroundingStatus
IntentDecision = intent_schemas_module.IntentDecision
IntentType = intent_schemas_module.IntentType
RiskLevel = intent_schemas_module.RiskLevel


class FakeRequest:
    def __init__(self, headers=None):
        self.headers = headers or {}


class DriverRequestModelTest(unittest.TestCase):
    def test_create_task_request_accepts_camel_case_payload(self):
        payload = {
            "userId": "user-1",
            "accountId": "account-1",
            "sessionId": "session-1",
            "taskId": "task-1",
            "taskName": "demo task",
            "taskDesc": "demo description",
            "prompt": "demo prompt",
        }

        req = CreateTaskRequest.model_validate(payload)

        self.assertEqual("user-1", req.user_id)
        self.assertEqual("account-1", req.account_id)
        self.assertEqual("session-1", req.session_id)
        self.assertEqual("task-1", req.task_id)
        self.assertEqual("demo task", req.task_name)
        self.assertEqual("demo description", req.task_desc)
        self.assertEqual("demo prompt", req.prompt)

    def test_create_task_request_accepts_account_id_payload(self):
        req = CreateTaskRequest.model_validate(
            {
                "userId": "user-1",
                "accountId": "account-1",
                "sessionId": "session-1",
                "taskId": "task-1",
                "taskName": "demo task",
                "prompt": "demo prompt",
            }
        )

        self.assertEqual("account-1", req.account_id)

    def test_create_task_request_can_generate_task_id_later(self):
        req = CreateTaskRequest.model_validate(
            {
                "userId": "user-1",
                "accountId": "account-1",
                "sessionId": "session-1",
                "prompt": "demo prompt",
            }
        )

        self.assertEqual("", req.task_id)
        self.assertEqual("", req.task_name)

    def test_create_task_request_accepts_notification_config(self):
        req = CreateTaskRequest.model_validate(
            {
                "userId": "user-1",
                "accountId": "account-1",
                "sessionId": "session-1",
                "prompt": "demo prompt",
                "notification": {
                    "callbackUrl": "https://hooks.example.com/task",
                    "notifyOn": ["terminal"],
                    "reminderSeconds": 30,
                },
            }
        )

        self.assertIsNotNone(req.notification)
        self.assertEqual("https://hooks.example.com/task", req.notification.callback_url)
        self.assertEqual(["terminal"], req.notification.notify_on)
        self.assertEqual(30, req.notification.reminder_seconds)

    def test_run_task_request_accepts_camel_case_payload(self):
        req = RunTaskRequest.model_validate(
            {
                "taskId": "task-1",
                "userId": "user-1",
                "accountId": "account-1",
                "sessionId": "session-1",
            }
        )

        self.assertEqual("task-1", req.task_id)
        self.assertEqual("user-1", req.user_id)
        self.assertEqual("account-1", req.account_id)
        self.assertEqual("session-1", req.session_id)

    def test_task_status_result_keeps_tracking_fields(self):
        result = TaskStatusResult(
            task_id="task-1",
            account_id="account-1",
            user_id="user-1",
            session_id="session-1",
            local_status="running",
            task_server_status="running",
        )

        self.assertEqual("task-1", result.task_id)
        self.assertEqual("running", result.local_status)

    def test_submit_request_accepts_camel_case_payload(self):
        req = SubmitRequest.model_validate(
            {
                "accountId": "account-1",
                "userId": "user-1",
                "sessionId": "session-1",
                "taskId": "task-1",
                "taskName": "demo task",
                "preferredMode": "sse",
                "prompt": "demo prompt",
            }
        )

        self.assertEqual("account-1", req.account_id)
        self.assertEqual("user-1", req.user_id)
        self.assertEqual("session-1", req.session_id)
        self.assertEqual("task-1", req.task_id)
        self.assertEqual("demo task", req.task_name)
        self.assertEqual("sse", req.preferred_mode)
        self.assertEqual("demo prompt", req.prompt)

    def test_submit_request_accepts_notification_config(self):
        req = SubmitRequest.model_validate(
            {
                "accountId": "account-1",
                "userId": "user-1",
                "sessionId": "session-1",
                "preferredMode": "task",
                "prompt": "demo prompt",
                "notification": {
                    "callbackUrl": "https://hooks.example.com/task",
                    "callbackHeaders": {"x-hook-token": "secret"},
                    "notifyOn": ["planned", "failed"],
                },
            }
        )

        self.assertEqual("https://hooks.example.com/task", req.notification.callback_url)
        self.assertEqual({"x-hook-token": "secret"}, req.notification.callback_headers)
        self.assertEqual(["planned", "failed"], req.notification.notify_on)

    def test_register_task_notification_request_accepts_camel_case_payload(self):
        req = RegisterTaskNotificationRequest.model_validate(
            {
                "accountId": "account-1",
                "userId": "user-1",
                "sessionId": "session-1",
                "callbackUrl": "https://hooks.example.com/task",
                "notifyOn": ["completed"],
                "reminderSeconds": 60,
            }
        )

        self.assertEqual("account-1", req.account_id)
        self.assertEqual("https://hooks.example.com/task", req.callback_url)
        self.assertEqual(["completed"], req.notify_on)
        self.assertEqual(60, req.reminder_seconds)


class DriverTaskNotificationTest(unittest.TestCase):
    def test_notify_on_aliases_expand_statuses(self):
        self.assertEqual(["canceled", "cancelled", "completed", "failed"], _normalize_notify_on(["terminal"]))
        self.assertIn("planning", _normalize_notify_on(["all"]))
        with self.assertRaises(ValueError):
            _normalize_notify_on(["unknown"])

    def test_callback_url_validates_scheme_and_allowlist(self):
        with patch.dict("os.environ", {"SUPERVISOR_TASK_CALLBACK_ALLOW_HOSTS": "hooks.example.com"}, clear=True):
            self.assertEqual(
                "https://hooks.example.com/task",
                _validate_callback_url("https://hooks.example.com/task"),
            )
            with self.assertRaises(ValueError):
                _validate_callback_url("https://evil.example.com/task")
            with self.assertRaises(ValueError):
                _validate_callback_url("file:///tmp/task")

    def test_register_notification_replays_current_matching_status(self):
        server = DriverServer.__new__(DriverServer)
        server.task_status_cache = {}
        server.task_notification_cache = {}
        scheduled = []

        def capture(coro):
            scheduled.append(coro)
            coro.close()

        server._schedule_async_callback = capture
        server._set_task_status("account-1", "user-1", "session-1", "task-1", "submitted")

        registered = server._register_task_notification(
            "account-1",
            "user-1",
            "session-1",
            "task-1",
            TaskNotificationConfig(
                callback_url="https://hooks.example.com/task",
                notify_on=["submitted"],
            ),
        )

        self.assertTrue(registered)
        self.assertEqual(1, len(scheduled))

    def test_register_notification_schedules_reminder(self):
        server = DriverServer.__new__(DriverServer)
        server.task_status_cache = {}
        server.task_notification_cache = {}
        scheduled = []

        def capture(coro):
            scheduled.append(coro)
            coro.close()

        server._schedule_async_callback = capture

        registered = server._register_task_notification(
            "account-1",
            "user-1",
            "session-1",
            "task-1",
            TaskNotificationConfig(
                callback_url="https://hooks.example.com/task",
                reminder_seconds=10,
            ),
        )

        self.assertTrue(registered)
        self.assertEqual(1, len(scheduled))


class SubmitModeSelectionTest(unittest.TestCase):
    def _grounded(
        self,
        *,
        status=GroundingStatus.ALLOWED,
        intent_type=IntentType.DIRECT_ANSWER,
        confidence=0.9,
        risk_level=RiskLevel.LOW,
    ):
        return GroundedIntent(
            status=status,
            decision=IntentDecision(
                intent_type=intent_type,
                confidence=confidence,
                risk_level=risk_level,
            ),
        )

    def test_direct_answer_defaults_to_sse_for_chat_ui(self):
        mode = _select_submit_mode(self._grounded(), "auto")

        self.assertEqual("sse", mode)

    def test_direct_answer_can_prefer_sync(self):
        mode = _select_submit_mode(self._grounded(), "sync")

        self.assertEqual("sync", mode)

    def test_external_capability_routes_to_task(self):
        mode = _select_submit_mode(
            self._grounded(intent_type=IntentType.ENTERPRISE_KNOWLEDGE),
            "auto",
        )

        self.assertEqual("task", mode)

    def test_grounding_status_maps_to_gate_modes(self):
        self.assertEqual(
            "confirm",
            _select_submit_mode(
                self._grounded(status=GroundingStatus.NEED_CONFIRMATION),
                "auto",
            ),
        )
        self.assertEqual(
            "clarify",
            _select_submit_mode(
                self._grounded(status=GroundingStatus.CLARIFY),
                "auto",
            ),
        )
        self.assertEqual(
            "unsupported",
            _select_submit_mode(
                self._grounded(status=GroundingStatus.UNSUPPORTED),
                "auto",
            ),
        )

    def test_adk_request_sets_both_account_state_keys(self):
        req = _build_adk_request(
            account_id="account-1",
            user_id="user-1",
            session_id="session-1",
            prompt="hello",
            streaming=True,
        )

        self.assertEqual("account-1", req["stateDelta"]["accountId"])
        self.assertEqual("account-1", req["stateDelta"]["account_id"])
        self.assertTrue(req["streaming"])


class DriverCorsConfigTest(unittest.TestCase):
    def test_allow_origins_defaults_to_wildcard(self):
        with patch.dict("os.environ", {}, clear=True):
            self.assertEqual(["*"], _get_allow_origins())

    def test_allow_origins_accepts_comma_separated_env(self):
        with patch.dict(
            "os.environ",
            {
                "SUPERVISOR_ALLOW_ORIGINS": ("https://console.example.com, regex:https://.*\\.example.com"),
            },
            clear=True,
        ):
            self.assertEqual(
                [
                    "https://console.example.com",
                    "regex:https://.*\\.example.com",
                ],
                _get_allow_origins(),
            )

    def test_allow_origins_can_be_disabled(self):
        with patch.dict("os.environ", {"SUPERVISOR_ALLOW_ORIGINS": "off"}, clear=True):
            self.assertIsNone(_get_allow_origins())


class DriverResourceConfigTest(unittest.TestCase):
    def test_resource_ids_can_be_disabled_for_local_dev(self):
        for value in ("", "none", "off", "false", "local"):
            with self.subTest(value=value):
                with patch.dict("os.environ", {"SUPERVISOR_RESOURCE_IDS": value}, clear=True):
                    self.assertEqual([], _get_resource_ids())

    def test_resource_ids_accept_comma_separated_env(self):
        with patch.dict(
            "os.environ",
            {"SUPERVISOR_RESOURCE_IDS": "resource-a, resource-b"},
            clear=True,
        ):
            self.assertEqual(["resource-a", "resource-b"], _get_resource_ids())


class DriverServerConfigTest(unittest.TestCase):
    def test_server_host_and_port_can_be_configured(self):
        with patch.dict(
            "os.environ",
            {"SUPERVISOR_HOST": "127.0.0.1", "SUPERVISOR_PORT": "18000"},
            clear=True,
        ):
            self.assertEqual("127.0.0.1", _get_server_host())
            self.assertEqual(18000, _get_server_port())

    def test_server_port_rejects_invalid_value(self):
        with patch.dict("os.environ", {"SUPERVISOR_PORT": "invalid"}, clear=True):
            with self.assertRaises(ValueError):
                _get_server_port()


class DriverTenantSecurityTest(unittest.TestCase):
    def test_account_id_rejects_illegal_scope_characters(self):
        with self.assertRaises(ValueError):
            validate_account_id("../account-b")

    def test_trusted_header_account_cannot_be_overridden_by_payload(self):
        request = FakeRequest(
            headers={
                "x-account-id": "account-a",
                "x-user-id": "user-1",
            }
        )

        with patch.dict("os.environ", {"SUPERVISOR_REQUIRE_TRUSTED_IDENTITY": "true"}, clear=True):
            with self.assertRaises(TenantAccessError):
                resolve_tenant_identity(
                    request,
                    account_id="account-b",
                    user_id="user-1",
                )

    def test_trusted_header_user_cannot_be_overridden_by_payload(self):
        request = FakeRequest(
            headers={
                "x-account-id": "account-a",
                "x-user-id": "user-1",
            }
        )

        with patch.dict("os.environ", {"SUPERVISOR_REQUIRE_TRUSTED_IDENTITY": "true"}, clear=True):
            with self.assertRaises(TenantAccessError):
                resolve_tenant_identity(
                    request,
                    account_id="account-a",
                    user_id="user-2",
                )

    def test_strict_mode_requires_trusted_identity(self):
        with patch.dict("os.environ", {"SUPERVISOR_REQUIRE_TRUSTED_IDENTITY": "true"}, clear=True):
            with self.assertRaises(TenantAccessError):
                resolve_tenant_identity(
                    FakeRequest(),
                    account_id="account-a",
                    user_id="user-1",
                )

    def test_local_mode_can_use_request_identity(self):
        with patch.dict("os.environ", {"SUPERVISOR_REQUIRE_TRUSTED_IDENTITY": "false"}, clear=True):
            identity = resolve_tenant_identity(
                FakeRequest(),
                account_id="account-a",
                user_id="user-1",
            )

        self.assertEqual("account-a", identity.account_id)
        self.assertEqual("user-1", identity.user_id)
        self.assertEqual("request", identity.account_source)


if __name__ == "__main__":
    unittest.main()
