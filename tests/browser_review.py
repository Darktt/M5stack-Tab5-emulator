"""Loopback-only, fixed-fixture browser lab. Run with python3 -B -m tests.browser_review."""

import hashlib
import json
import os
import secrets
import shutil
import tempfile
import threading
import time
from contextlib import closing
from http.server import BaseHTTPRequestHandler

from emulator.core.http import LimitedServer
from emulator.devices import DeviceError, DeviceSession
from emulator.devices.deployment import Deployment, simulate_deployment
from emulator.devices.operation_prompt import OperationPrompt
from emulator.devices.serial_monitor import SerialMonitor, Stream
from emulator.devices.usb_serial import SerialDiscovery
from emulator.devices.wifi import WifiDiscovery
from tests.device_replay import INITIAL, ROOT, MicroPythonCases, ReplayPeer, build_arduino


class PendingReview:
    """Keep the decision false until the issuing tab confirms this exact prompt."""

    def __init__(self, session, expected, deadline):
        self.key = secrets.token_urlsafe(24)
        self.deadline = deadline
        self.approved = False
        self.prompt = OperationPrompt(session, expected, self._decision)
        self.deploy = isinstance(expected, Deployment)

    def _decision(self, summary):
        return self.approved and summary == self.prompt.summary


class Review:
    """One document owns one selection and at most one outstanding prompt."""

    def __init__(self, fixtures, clock=time.monotonic, ttl=60):
        self.fixtures, self.clock, self.ttl = fixtures, clock, ttl
        self.lock = threading.Lock()
        self.closed = False
        self.selection = self.session = self.pending = self.run = None

    def close(self):
        with self.lock:
            self.pending = self.selection = self.run = None
            if self.session:
                self.session.disconnect()
            self.closed = True

    def _select(self, language, link):
        if self.selection == (language, link) and self.session.status()["state"] == "connected":
            return
        if self.session:
            self.session.disconnect()
        self.peer = ReplayPeer(self.fixtures[language])
        provider = (SerialDiscovery(lambda: [self.peer.port]) if link == "usb" else
                    WifiDiscovery(lambda: [self.peer.endpoint], clock=lambda: 0))
        self.session = DeviceSession(provider)
        self.device = self.session.select(self.peer.serial)
        self.selection = (language, link)
        self.run = None

    def prepare(self, language, link, action):
        with self.lock:
            if self.closed:
                raise DeviceError("closed")
            if self.pending and self.clock() < self.pending.deadline:
                raise DeviceError("busy")
            self.pending = None
            if (language not in ("cpp", "py") or link not in ("usb", "wifi")
                    or action not in ("deploy", "logs")):
                raise DeviceError("invalid_request")
            self._select(language, link)
            fixture = self.peer.fixture
            if action == "deploy":
                expected = Deployment(self.device, fixture.operation, fixture.target,
                                      len(fixture.payload), hashlib.sha256(fixture.payload).hexdigest())
            else:
                if not self.run:
                    raise DeviceError("no_run")
                expected = Stream(self.device, self.run, language)
            self.pending = PendingReview(self.session, expected, self.clock() + self.ttl)
            return {"id": self.pending.key, "summary": self.pending.prompt.summary, "ttl": self.ttl}

    def resolve(self, key, accepted):
        with self.lock:
            pending = self.pending
            if not pending or key != pending.key:
                raise DeviceError("stale")
            # Consume before doing any work, including operations that may fail.
            self.pending = None
            if self.clock() >= pending.deadline:
                raise DeviceError("expired")
            if accepted is not True:
                return {"status": "cancelled"}
            pending.approved = True
            prompt = pending.prompt
            if pending.deploy:
                fixture = self.peer.fixture
                receipt = simulate_deployment(self.session, fixture.operation, fixture.payload,
                                              approve=prompt)
                self.run = None
                self.run = self.peer.start(receipt, INITIAL.pins)
                return {"status": "deployed", "run": self.run}
            with closing(SerialMonitor(self.session, approve=prompt)) as monitor:
                count = 0
                for _ in range(3):
                    page = monitor.read()
                    if page.dropped or page.failure:
                        raise DeviceError("incomplete")
                    count += len(page.lines)
                    if page.eof:
                        return {"status": "read", "run": self.run, "lines": count}
                raise DeviceError("incomplete")


class ReviewServer(LimitedServer):
    def __init__(self, fixtures, ttl=60):
        self.page = (ROOT / "source" / "DeviceReview.html").read_bytes()
        self.fixtures, self.ttl = fixtures, ttl
        self.tabs = {}
        self.guard = threading.Lock()
        super().__init__(("127.0.0.1", 0), Handler)
        self.host = f"127.0.0.1:{self.server_port}"

    def new_tab(self):
        key = secrets.token_urlsafe(32)
        with self.guard:
            if len(self.tabs) >= 32:
                self.tabs.pop(next(iter(self.tabs))).close()
            self.tabs[key] = Review(self.fixtures, ttl=self.ttl)
        return key


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, status=200):
        html = isinstance(data, bytes)
        body = data if html else json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", ("text/html" if html else "application/json") + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; "
                         "style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.headers.get("Host") != self.server.host or self.path != "/":
            return self.reply({}, 404)
        self.reply(self.server.page.replace(b"__TAB_KEY__", self.server.new_tab().encode()))

    def do_POST(self):
        key = self.headers.get("X-Review-Tab")
        if (self.headers.get("Host") != self.server.host
                or self.headers.get("Origin") != "http://" + self.server.host
                or self.headers.get_content_type() != "application/json"):
            return self.reply({}, 403)
        with self.server.guard:
            tab = self.server.tabs.get(key)
            if tab and self.path == "/close":
                del self.server.tabs[key]
        if not tab:
            return self.reply({"error": "closed"}, 403)
        if self.path == "/close":
            tab.close()
            return self.reply({})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 512:
                raise ValueError
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise ValueError
            if self.path == "/prepare" and set(body) == {"language", "link", "action"}:
                result = tab.prepare(**body)
            elif self.path == "/resolve" and set(body) == {"key", "accepted"}:
                result = tab.resolve(**body)
            else:
                raise ValueError
        except ValueError:
            return self.reply({"error": "invalid_request"}, 400)
        except DeviceError as error:
            return self.reply({"error": error.reason}, 409)
        self.reply(result)


if __name__ == "__main__":
    compiler = shutil.which(os.getenv("CXX", "g++")) or shutil.which("clang++")
    if not compiler:
        raise SystemExit("需要 C++17 編譯器")
    with tempfile.TemporaryDirectory() as folder:
        fixtures = {"cpp": build_arduino(compiler, folder), "py": MicroPythonCases.fixture}
        with ReviewServer(fixtures) as server:
            print(f"模擬裝置確認測試  http://{server.host}/", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
