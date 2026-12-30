"""Check the manual Chromium retry job's verdict without Docker or a browser."""

import io
import re
import unittest
from unittest.mock import patch

from tests import test_browser_retry as replay


SUCCESS = "Chromium retry replay passed (7/7), clean recovery passed (4/4)"
LAUNCH = "probe: launch\n"
RETRY = "chromium cpp usb launch browser exited during launch retrying once\n"
TWICE = LAUNCH + RETRY + LAUNCH
RECOVERY = """test_cpp_usb (suite) ... ok
test_cpp_wifi (suite) ... ok
test_py_usb (suite) ... ok
test_py_wifi (suite) ... ok
Browser matrix passed (4/4)
"""


def failure(reason, prefix=LAUNCH):
    return 1, prefix + "chromium cpp usb " + reason + "\nBrowser run failed or incomplete\n"


class RetryJobTests(unittest.TestCase):
    def setUp(self):
        self.case = replay.BrowserRetry
        self.runs = []
        steps = "".join("cpp usb " + step + "\n" for step in replay.STEPS)
        self.responses = {
            "once": (0, TWICE + steps + "probe: deploy\n" * 5 + "Browser smoke passed\n"),
            "always": failure("launch browser exited during launch", TWICE),
            "missing": failure("launch missing browser executable"),
            "denied": failure("launch browser launch permission denied"),
            "load": failure("load failed", LAUNCH + "cpp usb load\n"),
            "summary": failure("narrow summary and Escape summary mismatch",
                               LAUNCH + "cpp usb load\ncpp usb narrow summary and Escape\n"),
            "clean": (0, RECOVERY),
        }
        setup = patch.multiple(self.case, __unittest_skip__=False, setUpClass=classmethod(lambda cls: None))
        setup.start()
        self.addCleanup(setup.stop)
        containers = patch.multiple(replay.docker, run_container=self.fake_container, check_removed=lambda name: None)
        containers.start()
        self.addCleanup(containers.stop)

    def fake_container(self, command, name, timeout, *, output):
        # Use the actual injected case, so running the wrong fault or order is observable.
        key = "clean"
        if "--smoke" in command:
            driver = replay.docker.ROOT / "tests/device_review_e2e.mjs"
            key = re.search(r"^const fault = '(\w+)'$", driver.read_text(encoding="utf-8"), re.M)[1]
        self.runs.append(key)
        code, log = self.responses[key]
        output.write(log + "private-sentinel\n")
        return code

    def verdict(self, expected=1):
        self.runs.clear()
        stream = io.StringIO()
        code = replay.run_retry(stream=stream)
        log = stream.getvalue()
        self.assertNotIn("private-sentinel", log)
        self.assertEqual(code, expected)
        self.assertEqual(log.splitlines().count(SUCCESS), int(expected == 0))

    def test_complete_ordered_replay(self):
        self.verdict(0)
        self.assertEqual(self.runs, list(self.responses))

    def test_missing_extra_duplicate_or_reordered_cases(self):
        names = replay.CASES
        for altered in (names[:-1], names + ("test_extra",), names[:1] + names[:-1], names[::-1]):
            with self.subTest(names=altered), patch.object(unittest.TestLoader, "getTestCaseNames",
                                                          return_value=list(altered)):
                self.verdict()
                self.assertFalse(self.runs)

    def test_skipped_or_expected_failure(self):
        def fail(case):
            case.fail("should not count as success")

        for replacement in (unittest.skip("unavailable")(lambda case: None), unittest.expectedFailure(fail)):
            with patch.object(self.case, "test_03_missing_executable", replacement):
                self.verdict()
                self.assertEqual(self.runs[-1], "clean")

    def test_wrong_retry_count_order_or_repeated_deployment(self):
        _, good = self.responses["once"]
        for change in (good.replace(TWICE, LAUNCH), good.replace(TWICE, RETRY + LAUNCH * 2),
                       good + LAUNCH, good + "probe: deploy\n", good + "cpp usb load\n"):
            self.responses["once"] = (0, change)
            self.verdict()
            self.assertEqual(self.runs[-1], "clean")

    def test_wrong_final_diagnostic_or_unexpected_success(self):
        _, log = self.responses["always"]
        # The first retry warning alone must not satisfy the final error check.
        for result in (failure("launch failed", TWICE), (1, TWICE + "Browser run failed or incomplete\n"),
                       (0, log), (1, log + "probe: deploy\n")):
            self.responses["always"] = result
            self.verdict()
            self.assertEqual(self.runs[-1], "clean")

    def test_non_retryable_errors(self):
        for fault in ("missing", "denied", "load", "summary"):
            _, log = self.responses[fault]
            with self.subTest(fault=fault), patch.dict(self.responses, {fault: (1, RETRY + LAUNCH + log)}):
                self.verdict()

    def test_cleanup_failure_survives_successful_recovery(self):
        checks = []

        def check(name):
            checks.append(name)
            if len(checks) == 2:
                raise RuntimeError("Browser test container cleanup failed")

        with patch.object(replay.docker, "check_removed", check):
            self.verdict()
        self.assertEqual(checks[::2], checks[1::2])
        self.assertEqual(len(checks), 14)
        self.assertEqual(self.runs, list(self.responses))

    def test_recovery_failure_timeout_or_docker_error(self):
        for status in (1, 124, 125):
            with self.subTest(status=status):
                self.responses["clean"] = (status, RECOVERY)
                self.verdict()

    def test_incomplete_duplicate_or_contaminated_recovery(self):
        for log in (RECOVERY.replace("test_py_wifi", "test_cpp_wifi"),
                    RECOVERY.replace("test_cpp_usb", "omitted"),
                    RECOVERY.replace("passed (4/4)", "failed"),
                    RECOVERY + "Browser matrix passed (4/4)\n", RECOVERY + LAUNCH):
            self.responses["clean"] = (0, log)
            self.verdict()
