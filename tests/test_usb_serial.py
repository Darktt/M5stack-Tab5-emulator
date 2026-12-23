"""Simulated USB Serial only. All traffic is exchanged as bytes in memory."""

import json
import unittest

from emulator.devices import DeviceError, DeviceSession
from emulator.devices.usb_serial import MAX_FRAME, SerialDiscovery, SimulatedPort


class Peer:
    def __init__(self, serial):
        self.port = SimulatedPort(serial, self.reply)
        self.requests = []
        self.override = {}

    def reply(self, wire):
        assert wire.endswith(b"\n") and wire.count(b"\n") == 1
        request = json.loads(wire)
        self.requests.append(request)
        if request["op"] == "identify":
            data = ["imu", "flash"]
        else:
            assert request["op"] == "read" and request["channel"] == "imu"
            data = {"accel_g": [0, 0, 1]}
        frame = json.dumps({
            "version": 1, "op": request["op"], "seq": request["seq"],
            "serial": self.port.serial, "model": "M5Stack Tab5", "data": data,
            **self.override,
        }).encode() + b"\r\n"
        return [frame[:1], frame[1:-1], frame[-1:]]


class SerialTests(unittest.TestCase):
    def setUp(self):
        self.a, self.b = Peer("A"), Peer("B")
        self.ports = [self.a.port, self.b.port]
        self.session = DeviceSession(SerialDiscovery(lambda: self.ports))

    def fails(self, reason, call, *args):
        with self.assertRaises(DeviceError) as caught:
            call(*args)
        self.assertEqual(caught.exception.reason, reason)

    def test_passive_discovery_and_filtering(self):
        self.ports.clear()
        self.assertEqual(self.session.discover(), ())
        self.ports.extend([Peer("").port, Peer("bad identifier").port,
                           SimulatedPort("C", self.a.reply, product="Other"),
                           self.a.port, self.b.port])
        self.assertEqual([d.device_id for d in self.session.discover()], ["A", "B"])
        self.fails("not_selected", self.session.capabilities)
        self.session.select("B")
        self.assertEqual(self.a.requests + self.b.requests, [])
        self.ports.append(Peer("B").port)
        self.fails("invalid_device_id", self.session.discover)
        self.fails("disconnected", self.session.capabilities)

    def test_fragmented_handshake_and_read_only_channels(self):
        self.session.select("B")
        self.ports.reverse()
        self.assertEqual(self.session.capabilities(), {"imu"})
        self.fails("unsupported", self.session.read, "flash")
        self.assertEqual(self.session.read("imu"), {"accel_g": [0, 0, 1]})
        self.assertEqual(self.b.requests, [
            {"version": 1, "op": "identify", "seq": 1},
            {"version": 1, "op": "read", "channel": "imu", "seq": 2},
        ])
        self.assertEqual(self.a.requests, [])

    def test_wrong_identity_clears_selection(self):
        for override in ({"serial": "B"}, {"model": "Other"}):
            with self.subTest(override=override):
                self.a.override = override
                self.session.select("A")
                self.fails("disconnected", self.session.read, "imu")
                self.fails("disconnected", self.session.capabilities)
        self.assertEqual([r["op"] for r in self.a.requests], ["identify"] * 2)

    def test_invalid_handshake_is_not_cached(self):
        self.session.select("A")
        for override in ({"version": 2}, {"seq": 0}, {"op": "read"}, {"data": [1]}):
            with self.subTest(override=override):
                self.a.override = override
                self.fails("invalid_response", self.session.capabilities)
        self.a.override = {}
        self.assertEqual(self.session.capabilities(), {"imu"})

    def test_timeout_malformed_and_oversized_frames(self):
        self.session.select("A")
        for chunks, reason in [
            ([], "failed"), ([b"{", b""], "failed"), ([b"\xff\n"], "invalid_response"),
            ([b"{}\n{}\n"], "invalid_response"), ([b"x" * MAX_FRAME, b"\n"], "invalid_response"),
        ]:
            with self.subTest(reason=reason):
                self.a.port.respond = lambda wire: chunks
                self.fails(reason, self.session.capabilities)
        self.assertEqual(self.session.status()["state"], "connected")

    def test_disconnect_mid_identification(self):
        def unplug(wire):
            yield b"{"
            self.a.port.connected = False

        self.a.port.respond = unplug
        self.session.select("A")
        self.fails("disconnected", self.session.capabilities)
        self.fails("disconnected", self.session.read, "imu")
        self.assertEqual(self.b.requests, [])

    def test_replacement_between_identify_and_read(self):
        replacement = Peer("A")

        def replace(wire):
            self.ports[0] = replacement.port
            return self.a.reply(wire)

        self.a.port.respond = replace
        self.session.select("A")
        self.fails("disconnected", self.session.read, "imu")
        self.assertEqual(len(self.a.requests), 1)
        self.assertEqual(replacement.requests, [])
        self.session.select("A")
        self.assertEqual(self.session.capabilities(), {"imu"})
        self.assertEqual(replacement.requests[0]["op"], "identify")

    def test_stale_or_wrong_device_read_is_rejected(self):
        self.session.select("A")
        self.session.capabilities()
        self.a.override = {"seq": 1}
        self.fails("invalid_response", self.session.read, "imu")
        self.a.override = {"serial": "B"}
        self.fails("disconnected", self.session.read, "imu")
        self.fails("disconnected", self.session.read, "imu")
        self.assertEqual(len(self.a.requests), 3)
        self.assertEqual(self.b.requests, [])

    def test_disconnect_mid_read_and_replug(self):
        self.session.select("A")
        self.session.capabilities()

        def unplug(wire):
            chunks = self.a.reply(wire)
            yield chunks[0]
            self.a.port.connected = False
            yield chunks[1]

        self.a.port.respond = unplug
        self.fails("disconnected", self.session.read, "imu")
        self.ports[0] = Peer("A").port
        self.fails("disconnected", self.session.read, "imu")
        self.assertEqual(self.b.requests, [])
        self.session.select("A")
        self.assertEqual(self.session.read("imu"), {"accel_g": [0, 0, 1]})
