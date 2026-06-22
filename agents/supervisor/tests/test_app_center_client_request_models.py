import importlib
import unittest
from unittest.mock import patch

from test_support import install_test_stubs

install_test_stubs()

app_center_module = importlib.import_module("client.app_center_client")
CreateTaskRequest = app_center_module.CreateTaskRequest
UpdateTaskRequest = app_center_module.UpdateTaskRequest


class AppCenterRequestModelTest(unittest.TestCase):
    def test_create_task_request_serializes_user_id_and_account_id(self):
        req = CreateTaskRequest(
            user_id="user-1",
            account_id="account-1",
            session_id="session-1",
            task_id="task-1",
            prompt="demo prompt",
            model="demo-model",
        )

        self.assertEqual(
            {
                "UserId": "user-1",
                "AccountID": "account-1",
                "SessionId": "session-1",
                "TaskId": "task-1",
                "TaskName": "",
                "TaskDesc": "",
                "Prompt": "demo prompt",
                "Model": "demo-model",
                "Mode": "automatic",
            },
            req.to_json(),
        )

    def test_update_task_request_serializes_user_id_and_account_id(self):
        req = UpdateTaskRequest(
            user_id="user-1",
            account_id="account-1",
            session_id="session-1",
            task_id="task-1",
            plan_type="superagent",
            plan='{"task_list":[]}',
        )

        payload = req.to_json()

        self.assertEqual("user-1", payload["UserId"])
        self.assertEqual("account-1", payload["AccountID"])
        self.assertEqual("session-1", payload["SessionId"])
        self.assertEqual("task-1", payload["TaskId"])

    def test_request_models_fallback_to_account_id_env_when_account_id_empty(self):
        with patch.dict("os.environ", {"ACCOUNT_ID": "env-account"}, clear=True):
            create_req = CreateTaskRequest(
                user_id="user-1",
                account_id=" ",
                session_id="session-1",
                task_id="task-1",
                prompt="demo prompt",
                model="demo-model",
            )
            update_req = UpdateTaskRequest(
                user_id="user-1",
                account_id="",
                task_id="task-1",
                plan_type="superagent",
                plan='{"task_list":[]}',
            )

            self.assertEqual("env-account", create_req.to_json()["AccountID"])
            self.assertEqual("env-account", update_req.to_json()["AccountID"])


if __name__ == "__main__":
    unittest.main()
