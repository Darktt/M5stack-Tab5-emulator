"""Exercise the manual job's exit status without starting Docker or a browser."""

import io
import subprocess
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch

from tests import test_browser_faults as replay


RECOVERY = """test_cpp_usb (suite) ... ok
test_cpp_wifi (suite) ... ok
test_py_usb (suite) ... ok
test_py_wifi (suite) ... ok
Browser matrix passed (4/4)
"""


class FaultJobTests(unittest.TestCase):
    def setUp(self):
        self.case = replay.BrowserFaults
        # Exercise the actual suite and recovery verdict with no Docker side effects.
        setup = patch.multiple(
            self.case, __unittest_skip__=False, setUpClass=classmethod(lambda cls: None),
            setUp=lambda case: None, inject=lambda *args, **kwargs: None,
            test_05_stopped_container=lambda case: None,
        )
        setup.start()
        self.addCleanup(setup.stop)
        driver = patch.object(subprocess, "run")
        self.run_browser = driver.start()
        self.addCleanup(driver.stop)

    def verdict(self, status=0, output=RECOVERY):
        self.run_browser.return_value = subprocess.CompletedProcess([], status, stdout=output)
        log = io.StringIO()
        with redirect_stderr(log):
            code = replay.run_faults(stream=log)
        self.assertNotIn("private-sentinel", log.getvalue())
        self.assertEqual("Browser fault replay passed (6/6)" in log.getvalue(), code == 0)
        return code

    def test_complete_replay(self):
        self.assertEqual(self.verdict(), 0)
        self.run_browser.assert_called_once()

    def test_missing_or_substituted_case(self):
        for name in replay.EXPECTED_CASES:
            with self.subTest(name=name), patch.object(self.case, name, None):
                self.assertEqual(self.verdict(), 1)
                with patch.object(self.case, "test_other", lambda case: None, create=True):
                    self.assertEqual(self.verdict(), 1)
        self.run_browser.assert_not_called()

    def test_skip_fails_job(self):
        with patch.object(self.case, "test_03_wrong_summary", unittest.skip("unavailable")(lambda case: None)):
            self.assertEqual(self.verdict(), 1)

    def test_unexpected_error_fails_job(self):
        def error(case):
            raise RuntimeError("unexpected error")

        with patch.object(self.case, "test_02_browser_launch", error):
            self.assertEqual(self.verdict(), 1)

    def test_cleanup_failure_survives_successful_recovery(self):
        def leftover(case):
            case.fail("container still present")

        with patch.object(self.case, "test_05_stopped_container", leftover):
            self.assertEqual(self.verdict(), 1)
        self.run_browser.assert_called_once()

    def test_unsuccessful_recovery(self):
        for status in (1, 124, 125):
            with self.subTest(status=status):
                self.assertEqual(self.verdict(status, RECOVERY + "private-sentinel"), 1)

    def test_incomplete_recovery(self):
        for output in (RECOVERY.replace("test_py_wifi", "test_py_usb"),
                       RECOVERY.replace("test_py_usb", "omitted"),
                       RECOVERY.replace("passed (4/4)", "failed")):
            with self.subTest(output=output):
                self.assertEqual(self.verdict(output=output + "private-sentinel"), 1)
