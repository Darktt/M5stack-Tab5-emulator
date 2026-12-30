"""Opt-in Docker fault replay. Run python3 -B -m tests.test_browser_faults."""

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


SUITE = "tests/test_device_review_e2e.py"
DRIVER = "tests/device_review_e2e.mjs"
EXPECTED_CASES = (
    "test_01_missing_combination",
    "test_02_browser_launch",
    "test_03_wrong_summary",
    "test_04_client_timeout",
    "test_05_stopped_container",
    "test_06_recovery",
)


@unittest.skipUnless(__name__ == "__main__", "Run python3 -B -m tests.test_browser_faults explicitly")
class BrowserFaults(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        docker.require_local_docker()
        subprocess.run(["docker", "image", "inspect", docker.IMAGE], check=True,
                       stdout=subprocess.DEVNULL, timeout=15)

    def setUp(self):
        self.name = "tab5-review-" + secrets.token_hex(8)
        docker.check_removed(self.name)

    def inject(self, file, original, replacement, expected, *, smoke=True, timeout=90, status=1):
        # Only the disposable copy changes. Refuse to run if the injection site drifted.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            for relative in docker.FILES:
                source = docker.ROOT / relative
                self.assertTrue(source.resolve() == source and source.is_file())
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
            path = root / file
            text = path.read_text(encoding="utf-8")
            self.assertEqual(text.count(original), 1, "fault injection site changed")
            path.write_text(text.replace(original, replacement), encoding="utf-8")

            command = docker.browser_command(self.name, smoke=smoke, verbose=True)
            with patch.object(docker, "ROOT", root), tempfile.TemporaryFile(mode="w+", encoding="utf-8") as log:
                code = docker.run_container(command, self.name, timeout, output=log)
                log.seek(0)
                output = log.read()

        docker.check_removed(self.name)
        self.assertEqual(code, status, "unexpected browser runner status")
        # Never include raw output, request data or page content in a failure report.
        for marker in expected:
            self.assertTrue(marker in output, f"missing diagnostic: {marker}")
        self.assertFalse("Browser matrix passed" in output or "Browser smoke passed" in output)

    def test_01_missing_combination(self):
        self.inject(SUITE, "def test_py_wifi(", "def omit_py_wifi(",
                    ["Browser suite mismatch", "found ['test_cpp_usb', 'test_cpp_wifi', 'test_py_usb']"],
                    smoke=False)

    def test_02_browser_launch(self):
        self.inject(DRIVER, "launch.executablePath = process.env.TAB5_CHROMIUM_PATH",
                    "launch.executablePath = '/missing-tab5-chromium'",
                    ["chromium cpp usb launch missing browser executable", "Browser run failed or incomplete"])

    def test_03_wrong_summary(self):
        self.inject(SUITE, "size=len(payload)", "size=len(payload) + 1",
                    ["chromium cpp usb narrow summary and Escape summary mismatch",
                     "Browser run failed or incomplete"])

    def test_04_client_timeout(self):
        # Only accept a timeout after Chromium reached the loopback page.
        self.inject(DRIVER, "await a.goto(options.url)",
                    """await a.goto(options.url)
      console.log('fault: holding loaded page')
      await new Promise(resolve => setTimeout(resolve, 60000))""",
                    ["cpp usb load", "fault: holding loaded page", "Browser container timed out"],
                    timeout=15, status=124)

    def test_05_stopped_container(self):
        # Deliberately omit --rm here. Remove only the container created by this probe.
        cid = subprocess.check_output([
            "docker", "create", "--pull=never", "--name", self.name, "--network=none",
            "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
            docker.IMAGE, "true",
        ], text=True, timeout=15).strip()
        try:
            subprocess.run(["docker", "start", "-a", cid], check=True, timeout=15)
            state = subprocess.check_output(["docker", "inspect", "-f", "{{.State.Status}}", cid],
                                            text=True, timeout=15)
            self.assertEqual(state.strip(), "exited")
            with self.assertRaisesRegex(RuntimeError, "cleanup failed"):
                docker.check_removed(self.name)
        finally:
            subprocess.run(["docker", "rm", "-f", cid], check=True, stdout=subprocess.DEVNULL, timeout=15)
        docker.check_removed(self.name)

    def test_06_recovery(self):
        # Exercise the unmodified public entry point, including its own cleanup checks.
        result = subprocess.run([sys.executable, "-B", str(docker.ROOT / "tests/run_browser_e2e.py"),
                                 "--verbose"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, check=False)
        self.assertEqual(result.returncode, 0, "full browser recovery failed")
        methods = re.findall(r"^(test_\w+) ", result.stdout, re.MULTILINE)
        self.assertTrue(sorted(methods) == ["test_cpp_usb", "test_cpp_wifi", "test_py_usb", "test_py_wifi"],
                        "missing or repeated browser recovery case")
        self.assertTrue("Browser matrix passed (4/4)" in result.stdout.splitlines(), "incomplete recovery")
        print("Browser recovery passed (4/4)", file=sys.stderr)


def run_faults(stream=None):
    """Run only the complete ordered replay, with recovery last."""
    stream = stream or sys.stderr
    names = unittest.defaultTestLoader.getTestCaseNames(BrowserFaults)
    if tuple(names) != EXPECTED_CASES:
        print("Fault replay case list mismatch", file=stream)
        return 1
    suite = unittest.TestSuite(BrowserFaults(name) for name in names)
    result = unittest.TextTestRunner(stream=stream, verbosity=2).run(suite)
    if (not result.wasSuccessful() or result.skipped or result.expectedFailures
            or result.testsRun != len(EXPECTED_CASES)):
        print("Fault replay failed or incomplete", file=stream)
        return 1
    print("Browser fault replay passed (6/6)", file=stream)
    return 0


if __name__ == "__main__":
    raise SystemExit(run_faults())
