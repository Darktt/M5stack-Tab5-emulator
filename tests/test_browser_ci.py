"""Check the standalone browser job's failure paths without Docker or a browser."""

import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests import run_browser_e2e as docker
from tests import test_device_review_e2e as browser


class BrowserMatrixTests(unittest.TestCase):
    def setUp(self):
        self.stream = io.StringIO()
        self.case = browser.DeviceReviewE2E
        fixture = browser.MicroPythonCases.fixture
        setup = patch.multiple(
            self.case, create=True, __unittest_skip__=False, setUpClass=classmethod(lambda cls: None),
            node="node", url="loopback", short_url="loopback", fixtures={"cpp": fixture, "py": fixture},
        )
        setup.start()
        self.addCleanup(setup.stop)
        driver = patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0))
        self.driver = driver.start()
        self.addCleanup(driver.stop)

    def run_job(self, **options):
        return browser.run_matrix(stream=self.stream, **options)

    def test_all_four(self):
        self.assertEqual(self.run_job(), 0)
        self.assertEqual(self.driver.call_count, 4)
        self.assertIn("matrix passed (4/4)", self.stream.getvalue())

    def test_smoke_is_separate(self):
        self.assertEqual(self.run_job(smoke=True), 0)
        self.driver.assert_called_once()
        self.assertNotIn("matrix passed", self.stream.getvalue())

    def test_each_missing_method(self):
        for name in ("test_cpp_usb", "test_cpp_wifi", "test_py_usb", "test_py_wifi"):
            with self.subTest(name=name), patch.object(self.case, name, None):
                self.assertEqual(self.run_job(), 1)
        self.driver.assert_not_called()

    def test_wrong_channel_duplicate_or_empty_flow(self):
        def duplicate(case):
            case.run_flow("py", "wifi")
            case.run_flow("py", "wifi")

        for replacement in (self.case.test_py_usb, lambda case: None, duplicate):
            with self.subTest(replacement=replacement), patch.object(self.case, "test_py_wifi", replacement):
                self.assertEqual(self.run_job(), 1)

    def test_zero_or_extra_methods(self):
        with patch.object(unittest.defaultTestLoader, "getTestCaseNames", return_value=[]):
            self.assertEqual(self.run_job(), 1)
        with patch.object(self.case, "test_extra", lambda case: None, create=True):
            self.assertEqual(self.run_job(), 1)
        self.driver.assert_not_called()

    def test_skipped_case(self):
        with patch.object(self.case, "test_cpp_usb", unittest.skip("unavailable")(lambda case: None)):
            self.assertEqual(self.run_job(), 1)

    def test_failed_driver_and_timeout(self):
        self.driver.return_value = subprocess.CompletedProcess([], 1)
        self.assertEqual(self.run_job(), 1)
        self.driver.side_effect = subprocess.TimeoutExpired("node", 150)
        self.assertEqual(self.run_job(), 1)


@unittest.skipUnless(shutil.which("node"), "Requires Node.js")
class BrowserLaunchTests(unittest.TestCase):
    def probe(self, fault, attempts, diagnostic):
        # Resolve a stub beside a disposable driver copy, without loading real Playwright.
        with tempfile.TemporaryDirectory() as folder:
            driver = Path(folder) / browser.DRIVER.name
            shutil.copyfile(browser.DRIVER, driver)
            stub = driver.parent / "node_modules/playwright"
            stub.mkdir(parents=True)
            (stub / "index.js").write_text("""
let attempts = 0
exports.chromium = { async launch() {
  console.log('attempt')
  const fault = process.env.FAULT
  if (++attempts === 1 || fault !== 'closed') throw new Error(fault + ' private-sentinel')
  return {version: () => 'stub', close: async () => {},
          newContext: async () => { throw new Error('private-sentinel') }}
} }
""", encoding="utf-8")
            result = subprocess.run(
                ["node", str(driver)], capture_output=True, text=True, timeout=10,
                input='{"engine":"chromium","language":"cpp","link":"usb"}',
                env=dict(os.environ, TAB5_CHROMIUM_PATH="/test/chromium", FAULT=fault))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.splitlines().count("attempt"), attempts)
        self.assertEqual(result.stderr.count("retrying once"), attempts - 1)
        self.assertIn(diagnostic, result.stderr)
        self.assertNotIn("private-sentinel", result.stderr)

    def test_configuration_errors_stop_immediately(self):
        self.probe("ENOENT", 1, "launch missing browser executable")
        self.probe("EACCES", 1, "launch browser launch permission denied")

    @unittest.skipUnless(sys.platform == "linux", "Linux system Chromium")
    def test_only_launch_is_retried_once(self):
        self.probe("closed", 2, "load failed")
        self.probe("unknown", 2, "launch failed")


class BrowserCleanupTests(unittest.TestCase):
    name = "tab5-review-0123456789abcdef"

    def invoke(self, outcome, remaining=b""):
        removed = subprocess.CompletedProcess([], 1)  # --rm may already have removed it
        checked = subprocess.CompletedProcess([], 0, stdout=remaining)
        with patch.object(docker, "sources", return_value=b""), patch.object(
            subprocess, "run", side_effect=[outcome, removed, checked]
        ) as run:
            status = docker.run_container(["docker", "run"], self.name, 700)
        self.assertEqual(run.call_args_list[1].args[0], ["docker", "rm", "-f", self.name])
        self.assertEqual(run.call_args_list[2].args[0],
                         ["docker", "ps", "-aq", "--filter", f"name=^/{self.name}$"])
        self.assertTrue(run.call_args_list[2].kwargs["check"])
        return status

    def test_cleanup_preserves_success_and_failure(self):
        for status in (0, 1, 125):
            with self.subTest(status=status):
                self.assertEqual(self.invoke(subprocess.CompletedProcess([], status)), status)

    def test_timeout_is_failure_and_cleans_up(self):
        with patch("sys.stderr", new=io.StringIO()):
            self.assertEqual(self.invoke(subprocess.TimeoutExpired("docker", 700)), 124)

    def test_leftover_fails_successful_run(self):
        with self.assertRaisesRegex(RuntimeError, "cleanup failed"):
            self.invoke(subprocess.CompletedProcess([], 0), remaining=b"container-id\n")
