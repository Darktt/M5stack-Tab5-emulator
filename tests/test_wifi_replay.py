"""Run both fixed programs over simulated Wi-Fi. No sockets or real devices."""

import json
import unittest

from emulator.devices.wifi import WifiDiscovery
from tests.device_replay import ArduinoCases, MicroPythonCases, ReplayPeer


class WifiCases:
    def discovery(self):
        self.now = 0
        self.other.endpoint.address = ("192.0.2.2", 7000)
        self.other.endpoint.expires_at = 120
        return WifiDiscovery(lambda: [peer.endpoint for peer in self.peers],
                             clock=lambda: self.now)

    def intercept(self, operation, change):
        # Deliver the request to the simulated peer first. A missing reply does
        # not imply that the device did not receive the request.
        endpoint = self.peer.endpoint
        respond = endpoint.respond

        def exchange(packet):
            request = json.loads(packet)
            response = respond(packet)
            if request["op"] == operation:
                return change(request, response)
            return response

        endpoint.respond = exchange

    def test_expired_target_never_falls_back(self):
        self.now = self.peer.endpoint.expires_at
        self.failure("select", "not_found")
        self.assertFalse(self.peer.calls)
        self.assertFalse(self.approvals)

    def test_address_collision_prevents_selection(self):
        self.other.endpoint.address = self.peer.endpoint.address
        self.failure("select", "ambiguous_endpoint")
        self.assertFalse(self.peer.calls)
        self.assertFalse(self.approvals)

    def test_renewal_while_receiving_logs(self):
        def renew(request, response):
            if request["after"] == 0:
                self.peer.endpoint.expires_at = 90
                self.now = 61
            return response

        self.intercept("serial_logs", renew)
        self.assertEqual(self.play()["comparison"], "matched")
        self.assertEqual(self.now, 61)
        self.assertEqual(self.peer.calls.count("begin"), 1)

    def test_address_change_during_deployment(self):
        def move(request, response):
            self.peer.endpoint.address = ("192.0.2.9", 7001)
            return response

        self.intercept("begin", move)
        self.failure("deployment.begin", "disconnected")
        self.assertEqual(self.peer.calls[-1], "begin")
        self.assertFalse(self.peer.files)

    def test_dropped_chunk_ack_stops_transfer(self):
        self.intercept("chunk", lambda request, response: None)
        report = self.failure("deployment.transfer", "timeout")
        self.assertEqual(report["deployment"], "failed")
        self.assertEqual(self.peer.calls.count("chunk"), 1)
        self.assertNotIn("finish", self.peer.calls)
        self.assertFalse(self.peer.files)

    def test_dropped_finish_datagram_stops_before_start(self):
        self.intercept("finish", lambda request, response: None)
        report = self.failure("deployment.verify", "timeout")
        self.assertEqual(report["deployment"], "unknown")
        self.assertIn(self.fixture.target, self.peer.files)
        self.assertEqual(self.peer.calls.count("finish"), 1)
        self.assertEqual(self.peer.generation, 0)
        self.assertNotIn("serial_status", self.peer.calls)

    def test_wrong_source_cannot_supply_serial_logs(self):
        self.intercept("serial_logs", lambda request, response:
                       (self.other.endpoint.address, response[1]))
        self.failure("monitor", "invalid_response")
        self.assertEqual(self.peer.calls.count("serial_logs"), 1)
        self.assertNotIn("read", self.peer.calls)

    def test_lease_expiry_during_last_hardware_read(self):
        def expire(request, response):
            if request["channel"] == "touch":
                self.now = self.peer.endpoint.expires_at
            return response

        self.intercept("read", expire)
        report = self.failure("hardware.touch", "disconnected")
        self.assertEqual(report["execution"], "completed")
        self.assertNotIn("differences", report)
        self.assertEqual(self.peer.calls.count("read"), 3)

    def test_late_hardware_reply_from_previous_association(self):
        old = []

        def remember(request, response):
            if request["channel"] == "gpio":
                old.append(response)
            return response

        self.intercept("read", remember)
        self.assertEqual(self.play()["comparison"], "matched")
        self.peer = self.peers[1] = ReplayPeer(self.fixture)

        def stale(request, response):
            # Reconnection reuses the serial, address, run ID and sequence.
            previous = json.loads(old[0][1])
            current = json.loads(response[1])
            self.assertNotEqual(previous.pop("session"), current.pop("session"))
            self.assertEqual(previous, current)
            return old[0]

        self.intercept("read", stale)
        self.failure("hardware.gpio", "invalid_response")
        self.assertEqual(self.peer.calls.count("read"), 1)
        self.assertEqual(len(self.approvals), 4)


class WifiMicroPythonTests(WifiCases, MicroPythonCases, unittest.TestCase):
    pass


class WifiArduinoTests(WifiCases, ArduinoCases, unittest.TestCase):
    pass
