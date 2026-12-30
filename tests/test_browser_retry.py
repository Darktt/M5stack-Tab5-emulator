"""Opt-in Linux Chromium retry replay. Run python3 -B -m tests.test_browser_retry."""

import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests import run_browser_e2e as docker


# Inserted only in the temporary driver. Count real Playwright launch calls, including
# failures before the executable starts. The wrapper and marker live on container tmpfs.
PROBE = r"""
import { writeFileSync } from 'node:fs'
const realLaunch = chromium.launch.bind(chromium)
chromium.launch = (...args) => {
  console.log('probe: launch')
  return realLaunch(...args)
}
const wrapper = '/tmp/tab5-chromium-probe'
if (fault === 'once' || fault === 'always') {
  process.env.TAB5_REAL_CHROMIUM = process.env.TAB5_CHROMIUM_PATH
  const script = [
    '#!/bin/sh', 'set -eu',
    'if [ ! -e /tmp/tab5-first-exit ]; then touch /tmp/tab5-first-exit; exit 42; fi',
    fault === 'always' ? 'exit 42' : 'exec "$TAB5_REAL_CHROMIUM" "$@"'
  ]
  writeFileSync(wrapper, script.join('\n') + '\n', {mode: 0o700, flag: 'wx'})
} else if (fault === 'denied') {
  writeFileSync(wrapper, '#!/bin/sh\nexit 1\n', {mode: 0o600, flag: 'wx'})
}
if (fault === 'load') options.url = 'http://127.0.0.1:1/'
else if (fault === 'summary') options.size++
else process.env.TAB5_CHROMIUM_PATH = wrapper
"""

STEPS = [
    "load", "narrow summary and Escape", "cancel", "dismiss", "keyboard confirmation",
    "independent log approval", "two tabs and duplicate confirmation",
    "reload with pending prompt", "log timeout and same-run recovery",
]
CASES = (
    "test_01_first_exit_recovers", "test_02_both_attempts_exit", "test_03_missing_executable",
    "test_04_permission_denied", "test_05_page_load", "test_06_summary", "test_07_clean_matrix",
)


@unittest.skipUnless(__name__ == "__main__", "Run python3 -B -m tests.test_browser_retry explicitly")
class BrowserRetry(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        docker.require_local_docker()
        subprocess.run(["docker", "image", "inspect", docker.IMAGE], check=True,
                       stdout=subprocess.DEVNULL, timeout=15)

    def run_browser(self, *, smoke):
        name = "tab5-review-" + secrets.token_hex(8)
        docker.check_removed(name)
        command = docker.browser_command(name, smoke=smoke, verbose=True)
        with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as log:
            status = docker.run_container(command, name, 210 if smoke else 700, output=log)
            log.seek(0)
            output = log.read()
        docker.check_removed(name)
        return status, output

    def probe(self, fault, attempts, steps, error=None):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            for relative in docker.FILES:
                source = docker.ROOT / relative
                self.assertTrue(source.resolve() == source and source.is_file())
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)

            driver = root / "tests/device_review_e2e.mjs"
            server = root / "tests/browser_review.py"
            self.insert_before(driver, "let step = 'launch'", f"const fault = '{fault}'\n" + PROBE)
            self.insert_before(server, "                receipt = simulate_deployment(",
                               '                print("probe: deploy", flush=True)\n')
            with patch.object(docker, "ROOT", root):
                status, output = self.run_browser(smoke=True)
        self.assertFalse(root.exists(), "temporary test copy was not removed")

        # Only report fixed labels and counts, never the browser log or request data.
        self.assertEqual(status, 1 if error else 0, "unexpected runner status")
        self.assertEqual(output.count("probe: launch"), attempts, "launch count")
        self.assertEqual(output.count("retrying once"), attempts - 1, "retry count")
        lines = output.splitlines()
        if attempts == 2:
            retry = "chromium cpp usb launch browser exited during launch retrying once"
            self.assertEqual(lines.count(retry), 1, "expected a single retry after process exit")
            self.assertTrue(output.index("probe: launch") < output.index(retry) < output.rindex("probe: launch"),
                            "unexpected retry order")
        # One complete browser flow deliberately approves five simulated deployments.
        self.assertEqual(output.count("probe: deploy"), 0 if error else 5, "deployment count")
        self.assertEqual(output.count("Browser smoke passed"), 0 if error else 1)
        self.assertEqual(output.count("Browser run failed or incomplete"), 1 if error else 0)
        if error:
            self.assertEqual(lines.count("chromium cpp usb " + error), 1, f"expected final error: {error}")
        observed = [line for line in lines if line.startswith("cpp usb ")]
        self.assertTrue(observed == ["cpp usb " + step for step in steps], "unexpected page steps")

    def insert_before(self, path, site, code):
        text = path.read_text(encoding="utf-8")
        self.assertEqual(text.count(site), 1, "retry injection site changed")
        path.write_text(text.replace(site, code + site), encoding="utf-8")

    def test_01_first_exit_recovers(self):
        self.probe("once", 2, STEPS)

    def test_02_both_attempts_exit(self):
        self.probe("always", 2, [], "launch browser exited during launch")

    def test_03_missing_executable(self):
        self.probe("missing", 1, [], "launch missing browser executable")

    def test_04_permission_denied(self):
        self.probe("denied", 1, [], "launch browser launch permission denied")

    def test_05_page_load(self):
        self.probe("load", 1, STEPS[:1], "load failed")

    def test_06_summary(self):
        self.probe("summary", 1, STEPS[:2], "narrow summary and Escape summary mismatch")

    def test_07_clean_matrix(self):
        status, output = self.run_browser(smoke=False)
        self.assertEqual(status, 0, "clean recovery failed")
        self.assertFalse("probe:" in output, "fault probe leaked into recovery")
        methods = re.findall(r"^(test_\w+) ", output, re.MULTILINE)
        self.assertTrue(sorted(methods) == ["test_cpp_usb", "test_cpp_wifi", "test_py_usb", "test_py_wifi"])
        self.assertEqual(output.splitlines().count("Browser matrix passed (4/4)"), 1, "matrix result count")


def run_retry(stream=None):
    """Run the complete ordered replay and publish success only after clean recovery."""
    stream = stream or sys.stderr
    names = unittest.TestLoader().getTestCaseNames(BrowserRetry)
    if tuple(names) != CASES:
        print("Unexpected Chromium retry case list", file=stream)
        return 1
    suite = unittest.TestSuite(BrowserRetry(name) for name in names)
    result = unittest.TextTestRunner(verbosity=2, stream=stream).run(suite)
    if not result.wasSuccessful() or result.testsRun != len(CASES) or result.skipped or result.expectedFailures:
        print("Chromium retry replay failed or incomplete", file=stream)
        return 1
    print("Chromium retry replay passed (7/7), clean recovery passed (4/4)", file=stream)
    return 0


if __name__ == "__main__":
    raise SystemExit(run_retry())
