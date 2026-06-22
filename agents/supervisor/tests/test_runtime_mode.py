import importlib
import os
import unittest

from test_support import install_test_stubs

install_test_stubs()

runtime_mode_module = importlib.import_module("runtime_mode")
RUNTIME_MODE_ORCHESTRATOR = runtime_mode_module.RUNTIME_MODE_ORCHESTRATOR
RUNTIME_MODE_PLANNER_EXECUTOR = runtime_mode_module.RUNTIME_MODE_PLANNER_EXECUTOR
is_orchestrator_mode = runtime_mode_module.is_orchestrator_mode
load_runtime_mode = runtime_mode_module.load_runtime_mode


class RuntimeModeTest(unittest.TestCase):
    def tearDown(self) -> None:
        os.environ.pop("SUPERVISOR_RUNTIME_MODE", None)

    def test_load_runtime_mode_defaults_to_planner_executor(self):
        os.environ.pop("SUPERVISOR_RUNTIME_MODE", None)
        self.assertEqual(RUNTIME_MODE_PLANNER_EXECUTOR, load_runtime_mode())

    def test_load_runtime_mode_accepts_orchestrator(self):
        os.environ["SUPERVISOR_RUNTIME_MODE"] = "orchestrator"
        self.assertEqual(RUNTIME_MODE_ORCHESTRATOR, load_runtime_mode())
        self.assertTrue(is_orchestrator_mode(load_runtime_mode()))

    def test_load_runtime_mode_falls_back_for_invalid_value(self):
        os.environ["SUPERVISOR_RUNTIME_MODE"] = "unsupported"
        self.assertEqual(RUNTIME_MODE_PLANNER_EXECUTOR, load_runtime_mode())


if __name__ == "__main__":
    unittest.main()
