import logging
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from logging_config import configure_supervisor_logging
from loguru import logger


class LoggingConfigTest(unittest.TestCase):
    def test_configure_supervisor_logging_writes_warning_error_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.dict(
                os.environ,
                {
                    "SUPERVISOR_LOG_DIR": tmpdir,
                    "SUPERVISOR_LOG_LEVEL": "INFO",
                    "SUPERVISOR_LOG_COMPRESSION": "",
                },
                clear=False,
            ):
                log_dir = configure_supervisor_logging()
                logger.bind(name="test").info("event=test.info")
                logger.bind(name="test").warning("event=test.warning")
                logging.getLogger("uvicorn.error").error("event=test.stdlib_error")
                logger.bind(name="test").warning(
                    "event=test.secret api_key={} bearer_header={}",
                    "sk-test-secret-value",
                    "Bearer abc.def.secret",
                )
                logger.complete()

            full_log = Path(log_dir) / "supervisor.log"
            warn_error_log = Path(log_dir) / "supervisor.warn-error.log"
            self.assertTrue(full_log.exists())
            self.assertTrue(warn_error_log.exists())
            self.assertIn("event=test.info", full_log.read_text())
            warn_error_text = warn_error_log.read_text()
            self.assertIn("event=test.warning", warn_error_text)
            self.assertIn("event=test.stdlib_error", warn_error_text)
            self.assertIn("api_key=<redacted>", warn_error_text)
            self.assertIn("Bearer <redacted>", warn_error_text)
            self.assertNotIn("sk-test-secret-value", warn_error_text)
            self.assertNotIn("abc.def.secret", warn_error_text)


if __name__ == "__main__":
    unittest.main()
