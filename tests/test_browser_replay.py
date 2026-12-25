"""Loopback HTTP tests for the simulated browser confirmation dialog."""

import json
import re
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from functools import wraps
from http.client import HTTPConnection

from tests.browser_review import ReviewServer
from tests.device_replay import ArduinoBuild, MicroPythonCases


def each_case(test):
    @wraps(test)
    def run(self):
        for language in ("cpp", "py"):
            for link in ("usb", "wifi"):
                with self.subTest(language=language, link=link):
                    self.options = {"language": language, "link": link}
                    self.tab = self.open_tab()
                    self.review = self.server.tabs[self.tab]
                    try:
                        test(self)
                    finally:
                        self.post("/close", {})
    return run


class BrowserReviewTests(ArduinoBuild, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.server = ReviewServer({"cpp": cls.fixture, "py": MicroPythonCases.fixture})
        cls.addClassCleanup(cls.server.server_close)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.server.shutdown)

    def request(self, method, path, body=None, headers=None):
        client = HTTPConnection(*self.server.server_address, timeout=10)
        try:
            client.request(method, path, body, headers or {})
            response = client.getresponse()
            self.assertEqual(response.getheader("Cache-Control"), "no-store")
            return response.status, response.read().decode()
        finally:
            client.close()

    def open_tab(self):
        status, html = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("<dialog ", html)
        return re.search(r"'X-Review-Tab':'([\w-]+)'", html)[1]

    def post(self, path, data, tab=None, status=200, **headers):
        values = {"Origin": "http://" + self.server.host, "Content-Type": "application/json",
                  "X-Review-Tab": tab or self.tab, **headers}
        code, body = self.request("POST", path, json.dumps(data), values)
        self.assertEqual(code, status, body)
        return json.loads(body)

    def prepare(self, action="deploy", **kwargs):
        return self.post("/prepare", dict(self.options, action=action), **kwargs)

    def decide(self, prompt, accepted=True, **kwargs):
        return self.post("/resolve", {"key": prompt["id"], "accepted": accepted}, **kwargs)

    def recover(self):
        result = self.decide(self.prepare())
        self.assertEqual(result["status"], "deployed")
        self.assertEqual(self.decide(self.prepare("logs")),
                         {"status": "read", "run": result["run"], "lines": 3})

    @each_case
    def test_summary_and_separate_log_confirmation(self):
        prompt = self.prepare()
        fixture = self.review.peer.fixture
        self.assertEqual(set(prompt), {"summary", "id", "ttl"})
        self.assertIn("USB Serial" if self.options["link"] == "usb" else "Wi-Fi", prompt["summary"])
        self.assertIn(fixture.target, prompt["summary"])
        self.assertRegex(prompt["summary"], r"SHA-256　[0-9a-f]{64}$")
        self.assertFalse(self.review.peer.calls)
        result = self.decide(prompt)
        self.assertEqual(result, {"status": "deployed", "run": "run-1"})
        logs = self.prepare("logs")
        self.assertIn("執行編號　run-1", logs["summary"])
        self.assertIn("Arduino C++" if fixture.language == "cpp" else "MicroPython", logs["summary"])
        self.assertNotIn("SHA-256", logs["summary"])
        self.assertNotIn("serial_logs", self.review.peer.calls)
        self.assertEqual(self.decide(logs), {"status": "read", "run": "run-1", "lines": 3})

    @each_case
    def test_cancel_and_non_boolean_never_authorize(self):
        for answer in (False, 1, "true", None):
            prompt = self.prepare()
            self.assertEqual(self.decide(prompt, answer), {"status": "cancelled"})
            self.assertEqual(self.decide(prompt, status=409), {"error": "stale"})
            self.assertFalse(self.review.peer.files)
        self.decide(self.prepare())
        logs = self.prepare("logs")
        self.decide(logs, False)
        self.assertNotIn("serial_logs", self.review.peer.calls)
        self.assertEqual(self.decide(self.prepare("logs"))["lines"], 3)

    @each_case
    def test_simultaneous_duplicate_decisions(self):
        for action, operation in (("deploy", "finish"), ("logs", "serial_logs")):
            prompt = self.prepare(action)
            self.assertEqual(self.prepare(action, status=409), {"error": "busy"})
            gate = threading.Barrier(2)

            def submit():
                gate.wait(timeout=5)
                return self.request("POST", "/resolve", json.dumps({"key": prompt["id"], "accepted": True}),
                                    {"X-Review-Tab": self.tab, "Origin": "http://" + self.server.host,
                                     "Content-Type": "application/json"})

            with ThreadPoolExecutor(2) as pool:
                results = [pool.submit(submit) for _ in range(2)]
                self.assertEqual(sorted(f.result()[0] for f in results), [200, 409])
            self.assertEqual(self.review.peer.calls.count(operation), 1 if action == "deploy" else 2)

    @each_case
    def test_cross_tab_approval_and_cancellation_rejected(self):
        other = self.open_tab()
        try:
            for action in ("deploy", "logs"):
                a, b = self.prepare(action), self.prepare(action, tab=other)
                self.assertEqual(a["summary"], b["summary"])
                self.assertNotEqual(a["id"], b["id"])
                self.assertEqual(self.decide(a, tab=other, status=409), {"error": "stale"})
                self.assertEqual(self.decide(b, False, status=409), {"error": "stale"})
                self.assertFalse(self.review.peer.files if action == "deploy" else
                                 "serial_logs" in self.review.peer.calls)
                self.assertEqual(self.decide(a), self.decide(b, tab=other))
        finally:
            self.post("/close", {}, tab=other)

    @each_case
    def test_deadline_and_late_reply_do_not_consume_replacement(self):
        self.review.clock = lambda: 0
        old = self.prepare()
        self.review.clock = lambda: old["ttl"]
        self.assertEqual(self.decide(old, status=409), {"error": "expired"})
        fresh = self.prepare()
        self.assertEqual(self.decide(old, status=409), {"error": "stale"})
        self.assertFalse(self.review.peer.calls)
        self.decide(fresh)
        logs = self.prepare("logs")
        self.review.clock = lambda: 2 * old["ttl"]
        new_logs = self.prepare("logs")
        self.assertEqual(self.decide(logs, status=409), {"error": "stale"})
        self.assertNotIn("serial_logs", self.review.peer.calls)
        self.assertEqual(self.decide(new_logs)["lines"], 3)

    @each_case
    def test_reselected_device_and_changed_file_require_new_review(self):
        prompt = self.prepare()
        peer = self.review.peer
        self.review.session.disconnect()
        self.review.session.select(peer.serial)
        self.assertEqual(self.decide(prompt, status=409), {"error": "selection_changed"})
        changed = self.prepare()
        original = peer.fixture
        peer.fixture = replace(original, payload=b"# changed")
        self.assertEqual(self.decide(changed, status=409), {"error": "confirmation_changed"})
        self.assertNotIn("begin", peer.calls)
        peer.fixture = original
        self.recover()

    @each_case
    def test_restart_rejects_pending_log_prompt(self):
        self.decide(self.prepare())
        logs = self.prepare("logs")
        self.review.peer.log.run_id = "new-run"
        self.assertEqual(self.decide(logs, status=409), {"error": "confirmation_changed"})
        self.assertNotIn("serial_logs", self.review.peer.calls)
        self.recover()

    @each_case
    def test_wrong_origin_extra_payload_and_closed_page(self):
        self.prepare(status=403, Origin="http://other.invalid")
        self.post("/prepare", dict(self.options, action="deploy", payload="ignored"), status=400)
        self.assertEqual(self.prepare("logs", status=409), {"error": "no_run"})
        prompt = self.prepare()
        self.post("/close", {})
        self.assertEqual(self.decide(prompt, status=403), {"error": "closed"})
        self.assertFalse(self.review.peer.calls)
        self.tab = self.open_tab()
        self.assertEqual(self.decide(prompt, status=409), {"error": "stale"})
        self.recover()
