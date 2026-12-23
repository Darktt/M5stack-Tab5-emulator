"""Offline device contract checks. No serial, network or Docker dependencies."""

import unittest
from unittest.mock import Mock

from emulator.core.state import DEFAULT_INPUT, HardwareState
from emulator.devices import DeviceError, DeviceInfo, DeviceSession, VirtualTab5


class FakeDevice:
    def __init__(self, device_id):
        self.info = DeviceInfo(device_id, "Fake Tab5", False)
        self.connected = True
        self.capabilities = frozenset({"imu"})
        self.read = Mock(return_value={"accel_g": [0, 0, 1]})


class DeviceTests(unittest.TestCase):
    def setUp(self):
        self.first = FakeDevice("a")
        self.second = FakeDevice("b")
        self.devices = [self.first, self.second]
        self.session = DeviceSession(lambda: self.devices)

    def fails(self, reason, operation, *args):
        with self.assertRaises(DeviceError) as caught:
            operation(*args)
        self.assertEqual(caught.exception.reason, reason)

    def test_empty_and_single_device_require_selection(self):
        self.devices.clear()
        self.assertEqual(self.session.discover(), ())
        self.fails("not_found", self.session.select, "a")
        self.devices.append(self.first)
        self.assertEqual(self.session.discover(), (self.first.info,))
        self.assertEqual(self.session.status(), {"state": "not_selected", "device_id": None})
        self.fails("not_selected", self.session.capabilities)
        self.fails("not_selected", self.session.read, "imu")
        self.first.read.assert_not_called()

    def test_explicit_selection_and_capabilities(self):
        self.assertEqual(self.session.discover(), (self.first.info, self.second.info))
        self.fails("not_selected", self.session.read, "imu")
        self.session.select("b")
        self.devices.reverse()
        self.assertEqual(self.session.status(), {"state": "connected", "device_id": "b"})
        self.assertEqual(self.session.capabilities(), {"imu"})
        self.fails("unsupported", self.session.read, "gpio")
        self.second.read.assert_not_called()
        self.assertEqual(self.session.read("imu"), {"accel_g": [0, 0, 1]})
        self.second.read.assert_called_once_with("imu")
        self.first.read.assert_not_called()

    def test_invalid_selection_and_ambiguous_id_clear_target(self):
        self.session.select("a")
        self.fails("not_found", self.session.select, "unknown")
        self.fails("not_selected", self.session.read, "imu")
        self.session.select("a")
        self.devices.append(FakeDevice("a"))
        self.fails("invalid_device_id", self.session.discover)
        self.fails("disconnected", self.session.read, "imu")
        self.first.read.assert_not_called()

    def test_disconnect_and_explicit_reselection(self):
        self.session.select("a")
        self.session.disconnect()
        self.fails("disconnected", self.session.capabilities)
        self.fails("disconnected", self.session.read, "imu")
        self.session.select("a")
        self.first.connected = False
        self.assertEqual(self.session.discover(), (self.second.info,))
        self.first.connected = True
        self.fails("disconnected", self.session.read, "imu")
        self.first.read.assert_not_called()
        self.session.select("a")
        self.session.read("imu")
        self.first.read.assert_called_once_with("imu")

    def test_replacement_during_read_discards_result(self):
        replacement = FakeDevice("a")
        self.session.select("a")

        def replace(channel):
            self.devices[0] = replacement
            return {"stale": True}

        self.first.read.side_effect = replace
        self.fails("disconnected", self.session.read, "imu")
        self.fails("disconnected", self.session.read, "imu")
        replacement.read.assert_not_called()
        self.session.select("a")
        self.session.read("imu")
        replacement.read.assert_called_once_with("imu")

    def test_link_loss_never_falls_back(self):
        snapshot = Mock(side_effect=lambda: HardwareState().snapshot(True, True))
        self.devices.append(VirtualTab5(snapshot))
        snapshot.reset_mock()
        self.session.select("b")
        self.second.read.side_effect = ConnectionError()
        self.fails("disconnected", self.session.read, "imu")
        self.assertEqual(self.session.status(), {"state": "disconnected", "device_id": None})
        self.fails("disconnected", self.session.read, "imu")
        self.second.read.assert_called_once_with("imu")
        self.first.read.assert_not_called()
        snapshot.assert_not_called()

    def test_discovery_failure_invalidates_selection(self):
        provider = Mock(return_value=self.devices)
        session = DeviceSession(provider)
        session.select("a")
        provider.side_effect = OSError()
        self.fails("failed", session.discover)
        provider.side_effect = None
        self.fails("disconnected", session.read, "imu")
        self.first.read.assert_not_called()

    def test_failed_read_is_distinct_from_link_loss(self):
        self.session.select("a")
        self.first.read.side_effect = TimeoutError()
        self.fails("failed", self.session.read, "imu")
        self.assertEqual(self.session.status()["state"], "connected")
        self.first.read.side_effect = ConnectionError()
        self.fails("disconnected", self.session.read, "imu")
        self.assertEqual(self.session.status()["state"], "disconnected")

    def test_virtual_live_snapshot_and_failed_read(self):
        state = HardwareState()
        device = VirtualTab5(lambda: state.snapshot(True, True))
        self.devices.append(device)
        self.assertTrue(self.session.select("tab5-0").virtual)
        self.assertEqual(self.session.capabilities(), {"gpio", "imu", "touch"})
        self.fails("unsupported", self.session.read, "execute")
        self.fails("failed", self.session.read, "imu")
        self.assertEqual(self.session.status()["state"], "connected")
        state.inputs(DEFAULT_INPUT)
        self.assertEqual(self.session.read("imu"), state.imu)
        state.output(b"@p 54 1")
        self.assertEqual(self.session.read("gpio")["outputs"], {"54": 1})
        self.assertEqual(self.session.read("touch"), state.touch)
