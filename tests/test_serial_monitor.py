"""Real output from fixed fixtures, exchanged through in-memory Tab5 peers."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from emulator.devices import DeviceError, DeviceSession
from emulator.devices.serial_monitor import MAX_BYTES, MAX_LINES, SerialLog, SerialMonitor
from emulator.devices.usb_serial import SerialDiscovery, SimulatedPort
from emulator.devices.wifi import SimulatedEndpoint, WifiDiscovery


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "SerialMonitor"


class Peer:
    def __init__(self, language="cpp"):
        self.log = SerialLog("run-1", language)
        self.serial = "A"
        self.features = ["serial_monitor"]
        self.calls = []
        self.edit = None
        self.port = SimulatedPort("A", self.serial_reply)
        self.endpoint = SimulatedEndpoint(
            "A", ("192.0.2.1", 7000), 30, lambda packet: (self.endpoint.address, self.reply(packet))
        )

    def serial_reply(self, packet):
        response = self.reply(packet)
        return [response[:10], response[10:] + b"\n"]

    def reply(self, packet):
        request = json.loads(packet)
        op = request["op"]
        self.calls.append(op)
        if op == "identify":
            data = self.features
        elif op == "serial_status":
            data = self.log.describe()
        elif op == "serial_logs":
            data = self.log.read(request["run_id"], request["after"])
            if self.edit:
                self.edit(data)
        else:
            raise AssertionError(op)
        return json.dumps({**request, "model": "M5Stack Tab5", "serial": self.serial,
                           "data": data}).encode()


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.peer = Peer()
        self.session = DeviceSession(SerialDiscovery(lambda: [self.peer.port]))
        self.session.select("A")

    def monitor(self):
        return SerialMonitor(self.session, approve=lambda stream: True)

    def fails(self, reason, call):
        with self.assertRaises(DeviceError) as caught:
            call()
        self.assertEqual(caught.exception.reason, reason)

    def check_output(self, language, raw, name):
        for link in ("serial", "wifi"):
            with self.subTest(link=link):
                self.peer = peer = Peer(language)
                if link == "wifi":
                    self.session = DeviceSession(WifiDiscovery(lambda: [peer.endpoint], lambda: 0))
                self.session.select("A")
                monitor = self.monitor()
                for byte in raw:
                    peer.log.feed(bytes([byte]))
                peer.log.finish()
                first, second = monitor.read(), monitor.read()
                self.assertEqual(first.stream.device.device_id, "A")
                self.assertEqual(first.stream.language, language)
                self.assertEqual(first.stream.run_id, "run-1")
                self.assertEqual(first.lines + second.lines, (name, "count=42", "測試完成"))
                self.assertEqual((first.cursor, second.cursor), (2, 3))
                self.assertFalse(first.eof)
                self.assertTrue(second.eof)
                self.fails("closed", monitor.read)

    def test_arduino_serial(self):
        compiler = shutil.which(os.getenv("CXX", "g++"))
        if not compiler:
            self.skipTest("C++17 compiler unavailable")
        with tempfile.TemporaryDirectory() as temp:
            exe = str(Path(temp) / "fixture.exe")
            subprocess.run([compiler, "-x", "c++", "-std=c++17", "-DTAB5_MONITOR_TEST",
                            str(EXAMPLE / "SerialMonitor.ino"), "-o", exe],
                           cwd=temp, check=True, timeout=30)
            raw = subprocess.check_output([exe], cwd=temp, timeout=5)
        self.check_output("cpp", raw.replace(b"\r\r\n", b"\r\n"), "Arduino C++")

    def test_micropython_print(self):
        runtime = shutil.which(os.getenv("MICROPYTHON", "micropython"))
        if not runtime:
            self.skipTest("Native MicroPython unavailable")
        with tempfile.TemporaryDirectory() as temp:
            raw = subprocess.check_output([runtime, str(EXAMPLE / "main.py")], cwd=temp, timeout=5)
        self.check_output("py", raw, "MicroPython")

    def test_permission_and_capability(self):
        self.fails("denied", lambda: SerialMonitor(self.session))
        self.fails("denied", lambda: SerialMonitor(self.session, approve=lambda stream: False))
        self.peer.features = []
        self.fails("unsupported", self.monitor)
        self.assertNotIn("serial_logs", self.peer.calls)
        self.session = DeviceSession(lambda: [])
        self.fails("not_selected", self.monitor)

    def test_live_lines_independent_cursors_and_partial_tail(self):
        a, b = self.monitor(), self.monitor()
        self.peer.log.feed(b"one\r")
        self.assertEqual(a.read().lines, ())
        self.peer.log.feed(b"\n\nlast")
        self.assertEqual(a.read().lines, ("one", ""))
        self.assertEqual(a.read().lines, ())
        self.assertEqual(b.read().lines, ("one", ""))
        self.peer.log.finish()
        self.assertEqual(a.read().lines, ("last",))
        self.assertTrue(b.read().eof)

    def test_runtime_failure_retains_last_lines(self):
        monitor = self.monitor()
        self.peer.log.feed(b"one\ntwo\nlast")
        self.peer.log.finish(failed=True)
        self.assertIsNone(monitor.read().failure)
        page = monitor.read()
        self.assertTrue(page.eof)
        self.assertEqual(page.lines, ("last",))
        self.assertEqual(page.failure, "runtime_failed")
        self.fails("closed", monitor.read)

    def test_reselection_during_approval_cannot_read(self):
        def approve(stream):
            self.session.select("A")
            return True

        monitor = SerialMonitor(self.session, approve=approve)
        self.fails("selection_changed", monitor.read)
        self.assertNotIn("serial_logs", self.peer.calls)

    def test_ring_reports_evictions(self):
        monitor = self.monitor()
        for i in range(MAX_LINES + 5):
            self.peer.log.feed(f"{i}\n".encode())
        page = monitor.read()
        self.assertEqual((page.lines, page.dropped, page.cursor), (("5", "6"), 5, 7))
        self.assertEqual(monitor.read().dropped, 0)

    def test_limit_and_invalid_utf8(self):
        self.peer.log.feed(b"x" * MAX_BYTES + b"\r\n")
        self.assertEqual(self.monitor().read().lines, ("x" * MAX_BYTES,))
        self.peer.log.feed(b"y" * (MAX_BYTES + 1))
        self.fails("output_limit", self.monitor().read)
        self.peer.log = SerialLog("other", "py")
        self.peer.log.feed(b"\xff\n")
        self.fails("invalid_utf8", self.monitor().read)

    def test_restart_never_reads_next_run(self):
        old = self.monitor()
        self.peer.log = SerialLog("run-2", "py")
        self.peer.log.feed(b"new\n")
        self.fails("run_changed", old.read)
        self.fails("closed", old.read)
        self.assertEqual(self.monitor().read().lines, ("new",))

    def test_timeout_keeps_cursor_for_manual_retry(self):
        def lose(data):
            raise TimeoutError()

        monitor = self.monitor()
        self.peer.log.feed(b"first\n")
        self.peer.edit = lose
        self.fails("timeout", monitor.read)
        self.assertEqual(self.peer.calls.count("serial_logs"), 1)
        self.peer.edit = None
        self.assertEqual(monitor.read().lines, ("first",))

    def test_invalid_page_fails_closed(self):
        for fields in ({"after": 1}, {"cursor": -1}, {"lines": [123], "cursor": 1}, {"eof": 1},
                       {"failure": "untrusted details"}):
            with self.subTest(fields=fields):
                monitor = self.monitor()
                self.peer.edit = lambda data: data.update(fields)
                self.fails("invalid_response", monitor.read)
                self.fails("closed", monitor.read)

    def test_reselect_and_explicit_close(self):
        monitor = self.monitor()
        self.session.select("A")
        self.fails("selection_changed", monitor.read)
        monitor = self.monitor()
        monitor.close()
        self.fails("closed", monitor.read)
        self.assertNotIn("serial_logs", self.peer.calls)

    def test_identity_change_and_unplug(self):
        for failure in ("wrong_id", "unplug"):
            with self.subTest(failure=failure):
                self.peer = Peer()
                self.session.select("A")
                monitor = self.monitor()
                self.peer.log.feed(b"pending\n")
                if failure == "wrong_id":
                    self.peer.serial = "B"
                else:
                    self.peer.edit = lambda data: setattr(self.peer.port, "connected", False)
                self.fails("disconnected", monitor.read)
                self.assertEqual(self.session.status()["state"], "disconnected")
                self.fails("closed", monitor.read)

    def test_wifi_replacement_discards_late_page(self):
        original = self.peer
        self.session = DeviceSession(WifiDiscovery(lambda: [self.peer.endpoint], lambda: 0))
        self.session.select("A")
        monitor = self.monitor()
        original.log.feed(b"late\n")
        original.edit = lambda data: setattr(self, "peer", Peer())
        self.fails("disconnected", monitor.read)
        self.assertFalse(self.peer.calls)
        self.session.select("A")
        self.fails("closed", monitor.read)
        self.assertEqual(self.monitor().read().lines, ())
