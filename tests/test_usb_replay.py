"""Run the shared device scenarios over simulated USB Serial."""

import unittest

from emulator.devices.usb_serial import SerialDiscovery
from tests.device_replay import ArduinoCases, MicroPythonCases


class UsbTransport:
    def discovery(self):
        return SerialDiscovery(lambda: [peer.port for peer in self.peers])


class UsbReplayTests(UsbTransport, MicroPythonCases, unittest.TestCase):
    pass


class ArduinoReplayTests(UsbTransport, ArduinoCases, unittest.TestCase):
    pass
