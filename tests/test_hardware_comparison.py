"""Offline comparisons against HardwareState using both simulated transports."""

import json
import unittest
from copy import deepcopy
from functools import wraps
from pathlib import Path

from emulator.core.state import HardwareState
from emulator.devices import DeviceSession
from emulator.devices.comparison import Difference, HardwareError, compare_hardware, read_hardware
from emulator.devices.usb_serial import SerialDiscovery, SimulatedPort
from emulator.devices.wifi import SimulatedEndpoint, WifiDiscovery


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def reference(gpio, outputs, accel, gyro, touch):
    pins = [gpio.get(str(n), -1) for n in range(55)]
    state = HardwareState()
    state.inputs(" ".join(map(str, [*touch, *accel, *gyro, *pins])))
    for pin, level in outputs.items():
        state.output(f"@p {pin} {level}".encode())
    return state.snapshot(True, True)


class Peer:
    def __init__(self, serial, number):
        self.serial = serial
        self.features = ["gpio", "imu", "touch"]
        self.data = {
            "gpio": {"inputs": {"53": 1}, "outputs": {"54": 0}},
            "imu": {"accel_g": [0, -0.5, 1], "gyro_dps": [-45, 90, 0]},
            "touch": {"pressed": True, "x": 640, "y": 360},
        }
        self.calls = []
        self.hook = None
        self.port = SimulatedPort(serial, self.serial_reply)
        self.endpoint = SimulatedEndpoint(
            serial, (f"192.0.2.{number}", 7000), 30,
            lambda wire: (self.endpoint.address, self.reply(wire)),
        )

    def serial_reply(self, wire):
        packet = self.reply(wire)
        return [packet[:8], packet[8:] + b"\n"]

    def reply(self, wire):
        request = json.loads(wire)
        if request["op"] == "identify":
            channel, data = "identify", self.features
        elif request["op"] == "read":
            channel = request["channel"]
            data = self.data[channel]
        else:
            raise AssertionError("Only read-only requests are allowed")
        self.calls.append(channel)
        if self.hook:
            self.hook(channel)
        return json.dumps({**request, "model": "M5Stack Tab5", "serial": self.serial,
                           "data": data}).encode()


def both_links(test):
    @wraps(test)
    def run(self):
        for link in ("serial", "wifi"):
            with self.subTest(link=link):
                self.a, self.b = Peer("A", 1), Peer("B", 2)
                if link == "serial":
                    provider = SerialDiscovery(lambda: [self.a.port, self.b.port])
                else:
                    provider = WifiDiscovery(lambda: [self.a.endpoint, self.b.endpoint], lambda: 0)
                self.session = DeviceSession(provider)
                self.expected = reference({"53": 1}, {"54": 0}, [0, -0.5, 1],
                                          [-45, 90, 0], [1, 640, 360])
                test(self)
    return run


class ComparisonTests(unittest.TestCase):
    def fails(self, channel, reason, **options):
        with self.assertRaises(HardwareError) as caught:
            compare_hardware(self.session, self.expected, **options)
        self.assertEqual((caught.exception.channel, caught.exception.reason), (channel, reason))

    @both_links
    def test_read_and_match(self):
        self.session.select("A")
        for data in self.a.data.values():
            data["state_revision"] = 17
        result = compare_hardware(self.session, self.expected)
        self.assertTrue(result.matched)
        self.assertEqual(result.reading.device.device_id, "A")
        self.assertEqual(result.reading.state_revision, 17)
        self.assertEqual(self.a.calls, ["identify", "gpio", "imu", "touch"])
        self.assertEqual(self.b.calls, [])

    @both_links
    def test_replay_hardware_scenario(self):
        case = json.loads((EXAMPLES / "HardwareScenario/scenario.json").read_text(encoding="utf-8"))
        self.session.select("A")
        initial = case["initial"]
        inputs = initial["gpio"]
        outputs = initial["outputs"]
        self.a.data["gpio"] = {"inputs": inputs, "outputs": deepcopy(outputs)}
        self.a.data["imu"] = {key: initial[key] for key in ("accel_g", "gyro_dps")}
        edges = [
            {"accel_g": [0.501, -0.501, 1.5], "expect": {"46": 1, "47": 1}},
            {"accel_g": [0.5, -0.5, 1.5], "expect": {"46": 0, "47": 0}},
        ]
        for step in case["steps"] + edges:
            inputs = step.get("gpio", inputs)
            self.a.data["gpio"]["inputs"] = inputs
            for field in ("accel_g", "gyro_dps"):
                if field in step:
                    self.a.data["imu"][field] = step[field]
            accel = self.a.data["imu"]["accel_g"]
            gyro = self.a.data["imu"]["gyro_dps"]
            # The mock derives its output levels independently of the expected pins.
            self.a.data["gpio"]["outputs"] = {
                "54": inputs["53"], "46": int(accel[0] > 0.5), "47": int(accel[1] < -0.5),
                "48": int(accel[2] > 1.5), "49": int(gyro[0] < -20),
                "50": int(gyro[1] > 20), "51": int(gyro[2] < -20),
            }
            outputs.update(step["expect"])
            expected = reference(inputs, outputs, accel, gyro, [1, 640, 360])
            result = compare_hardware(self.session, expected)
            self.assertTrue(result.matched, result.differences)

    @both_links
    def test_touch_press_move_and_release(self):
        self.session.select("A")
        for pressed, x, y in [(1, 0, 0), (1, 1279, 719), (0, 1279, 719)]:
            self.a.data["touch"] = {"pressed": bool(pressed), "x": x, "y": y}
            expected = reference({"53": 1}, {"54": 0}, [0, -0.5, 1], [-45, 90, 0],
                                 [pressed, x, y])
            self.assertTrue(compare_hardware(self.session, expected).matched)

    @both_links
    def test_multiple_differences_and_missing_pins(self):
        self.session.select("A")
        self.a.data["gpio"] = {"inputs": {"53": 0}, "outputs": {"46": 1}}
        self.a.data["imu"]["gyro_dps"][1] = 89
        self.a.data["touch"]["x"] = 641
        result = compare_hardware(self.session, self.expected, gyro_tol=0.5)
        self.assertFalse(result.matched)
        self.assertEqual(result.differences, (
            Difference("gpio.inputs.53", 1, 0), Difference("gpio.outputs.46", None, 1),
            Difference("gpio.outputs.54", 0, None), Difference("imu.gyro_dps.y", 90, 89, 0.5),
            Difference("touch.x", 640, 641),
        ))
        self.assertEqual(self.session.status()["state"], "connected")

    @both_links
    def test_tolerance_and_release(self):
        self.session.select("A")
        self.a.data["imu"]["accel_g"][2] = 1.125
        self.a.data["imu"]["gyro_dps"][0] = -44.5
        self.a.data["touch"] = {"pressed": False, "x": 0, "y": 0}
        result = compare_hardware(self.session, self.expected)
        self.assertEqual([d.field for d in result.differences],
                         ["imu.accel_g.z", "imu.gyro_dps.x", "touch.pressed"])
        self.expected["touch"]["pressed"] = False
        self.assertTrue(compare_hardware(self.session, self.expected,
                                         accel_tol=0.125, gyro_tol=0.5).matched)

    @both_links
    def test_selection_and_unsupported(self):
        self.fails("select", "not_selected")
        self.session.select("A")
        self.a.features.remove("touch")
        self.fails("touch", "unsupported")
        self.assertEqual(self.a.calls, ["identify"])

    @both_links
    def test_invalid_reference_and_tolerance_before_contact(self):
        self.session.select("A")
        for tolerance in (-1, True, float("inf"), float("nan")):
            self.fails("imu", "invalid_tolerance", accel_tol=tolerance)
        self.expected["imu"] = None
        self.fails("imu", "invalid_reference")
        self.assertFalse(self.a.calls)

    @both_links
    def test_invalid_responses(self):
        self.session.select("A")
        for channel, field, bad in (
            ("gpio", "state_revision", None), ("gpio", "inputs", {"55": 1}), ("gpio", "outputs", {"0": True}),
            ("gpio", "inputs", {"53": 2}), ("imu", "accel_g", [0, 1]),
            ("imu", "gyro_dps", [0, 1, float("nan")]), ("touch", "pressed", 1),
            ("touch", "x", 1280), ("touch", "y", -1),
        ):
            data = self.a.data[channel]
            old = data.copy()
            data[field] = bad
            self.fails(channel, "invalid_response")
            self.a.data[channel] = old

    @both_links
    def test_mixed_revisions(self):
        self.session.select("A")
        self.a.data["gpio"]["state_revision"] = 1
        self.a.data["imu"]["state_revision"] = 2
        self.fails("imu", "state_changed")
        self.assertNotIn("touch", self.a.calls)

    @both_links
    def test_timeout_without_automatic_retry(self):
        self.session.select("A")

        def timeout(channel):
            if channel == "imu":
                raise TimeoutError()

        self.a.hook = timeout
        self.fails("imu", "timeout")
        self.assertEqual(self.a.calls, ["identify", "gpio", "imu"])
        self.a.hook = None
        self.assertEqual(read_hardware(self.session).touch, self.expected["touch"])

    @both_links
    def test_disconnect_then_reselect(self):
        self.session.select("A")

        def unplug(channel):
            if channel == "imu":
                self.a.port.connected = self.a.endpoint.online = False

        self.a.hook = unplug
        self.fails("imu", "disconnected")
        self.fails("select", "disconnected")
        self.assertEqual(self.a.calls, ["identify", "gpio", "imu"])
        self.assertEqual(self.b.calls, [])
        self.session.select("B")
        self.assertEqual(read_hardware(self.session).device.device_id, "B")

    @both_links
    def test_same_id_replacement_discards_last_reply(self):
        self.session.select("A")

        def replace(channel):
            if channel == "touch":
                self.a = Peer("A", 1)

        self.a.hook = replace
        self.fails("touch", "disconnected")
        self.assertFalse(self.a.calls)

    @both_links
    def test_wrong_identity_during_read(self):
        self.session.select("A")

        def change_identity(channel):
            if channel == "gpio":
                self.a.serial = "B"

        self.a.hook = change_identity
        self.fails("gpio", "disconnected")
        self.assertEqual(self.a.calls, ["identify", "gpio"])
        self.assertEqual(self.b.calls, [])

    @both_links
    def test_reselection_during_read(self):
        self.session.select("A")

        def reselect(channel):
            if channel == "gpio":
                self.session.select("A")

        self.a.hook = reselect
        self.fails("gpio", "selection_changed")
        self.assertNotIn("imu", self.a.calls)
