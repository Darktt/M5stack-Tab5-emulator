"""Opt-in browser tests. Run TAB5_TEST_BROWSER=chromium python3 -B -m unittest tests.test_device_review_e2e -v."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import unittest
from pathlib import Path

from tests.browser_review import ReviewServer
from tests.device_replay import ArduinoBuild, MicroPythonCases


ENGINE = os.environ.get("TAB5_TEST_BROWSER")
DRIVER = Path(__file__).with_name("device_review_e2e.mjs")
EXPECTED = {
    "test_cpp_usb": ("cpp", "usb"),
    "test_cpp_wifi": ("cpp", "wifi"),
    "test_py_usb": ("py", "usb"),
    "test_py_wifi": ("py", "wifi"),
}


@unittest.skipUnless(ENGINE, "Set TAB5_TEST_BROWSER to run optional Playwright tests")
class DeviceReviewE2E(ArduinoBuild, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if ENGINE not in ("chromium", "firefox", "webkit"):
            raise ValueError("TAB5_TEST_BROWSER must be chromium, firefox or webkit")
        cls.node = shutil.which("node")
        if not cls.node:
            raise unittest.SkipTest("Node.js unavailable")
        probe = subprocess.run([cls.node, "-e", "require('playwright')"], cwd=DRIVER.parent,
                               capture_output=True, timeout=15)
        if probe.returncode:
            raise unittest.SkipTest("Node.js playwright package unavailable")
        super().setUpClass()
        cls.fixtures = {"cpp": cls.fixture, "py": MicroPythonCases.fixture}
        cls.url = cls.start_service(60)
        cls.short_url = cls.start_service(4)

    @classmethod
    def start_service(cls, ttl):
        server = ReviewServer(cls.fixtures, ttl=ttl)
        cls.addClassCleanup(server.server_close)
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        worker.start()
        cls.addClassCleanup(worker.join)
        cls.addClassCleanup(server.shutdown)
        return "http://" + server.host + "/"

    def setUp(self):
        self.completed = []

    def run_flow(self, language, link):
        payload = self.fixtures[language].payload
        # Pass only public expectations. Never export raw files, tabs or request data.
        options = dict(engine=ENGINE, url=self.url, shortUrl=self.short_url,
                       language=language, link=link, size=len(payload),
                       digest=hashlib.sha256(payload).hexdigest())
        result = subprocess.run([self.node, str(DRIVER)], input=json.dumps(options),
                                text=True, timeout=150)
        self.assertEqual(result.returncode, 0, f"{ENGINE} {language}/{link} browser flow failed")
        self.completed.append((language, link))

    def test_cpp_usb(self):
        self.run_flow("cpp", "usb")

    def test_cpp_wifi(self):
        self.run_flow("cpp", "wifi")

    def test_py_usb(self):
        self.run_flow("py", "usb")

    def test_py_wifi(self):
        self.run_flow("py", "wifi")


def run_matrix(smoke=False, *, stream=None):
    """Require each expected method and its actual successful browser flow exactly once."""
    stream = stream or sys.stderr
    expected = {"test_cpp_usb": EXPECTED["test_cpp_usb"]} if smoke else EXPECTED
    names = list(expected) if smoke else unittest.defaultTestLoader.getTestCaseNames(DeviceReviewE2E)
    if sorted(names) != sorted(expected):
        print("Browser suite mismatch. Expected", sorted(expected), "found", names, file=stream)
        return 1

    cases = {name: DeviceReviewE2E(name) for name in names}
    result = unittest.TextTestRunner(stream=stream, verbosity=2).run(unittest.TestSuite(cases.values()))
    if not result.wasSuccessful() or result.skipped or result.testsRun != len(expected):
        print("Browser run failed or incomplete", file=stream)
        return 1
    for name, case in cases.items():
        if case.completed != [expected[name]]:
            print("Browser flow missing, duplicated or incorrect for", name, file=stream)
            return 1
    print("Browser smoke passed" if smoke else "Browser matrix passed (4/4)", file=stream)
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--smoke", action="store_true")
    raise SystemExit(run_matrix(parser.parse_args().smoke))
