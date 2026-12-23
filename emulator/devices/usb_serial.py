"""Offline USB Serial model. Only explicitly supplied in-memory ports exist."""

import json
from dataclasses import dataclass
from typing import Callable, Iterable

from . import DeviceError
from ._protocol import MODEL, ProtocolTab5, valid_serial


MAX_FRAME = 4096


@dataclass(eq=False)
class SimulatedPort:
    """One attachment. A new attachment must use a fresh port object.

    The simulated peer accepts one complete request and yields response chunks.
    An empty chunk or exhaustion before LF represents a simulated read timeout.
    """

    serial: str
    respond: Callable[[bytes], Iterable[bytes]]
    product: str = MODEL
    connected: bool = True


class SerialTab5(ProtocolTab5):
    def __init__(self, port):
        super().__init__(port.serial)
        self._port = port

    @property
    def connected(self):
        return self._port.connected

    def _exchange(self, request):
        wire = json.dumps(request).encode() + b"\n"
        buffer = bytearray()
        for chunk in self._port.respond(wire):
            self._check_link()
            if not chunk:
                raise TimeoutError()
            if len(buffer) + len(chunk) > MAX_FRAME:
                raise DeviceError("invalid_response")
            buffer.extend(chunk)
            if b"\n" in chunk:
                break
        self._check_link()
        if b"\n" not in buffer:
            raise TimeoutError()
        if buffer.find(b"\n") != len(buffer) - 1:
            raise DeviceError("invalid_response")
        return buffer


class SerialDiscovery:
    """Preserve handles across polls, never across removal or replacement."""

    def __init__(self, ports: Callable[[], Iterable[SimulatedPort]]):
        self._ports = ports
        self._handles = {}

    def __call__(self):
        current = {}
        for port in self._ports():
            if not port.connected or port.product != MODEL:
                continue
            if not valid_serial(port.serial):
                continue
            device = self._handles.get(port)
            if device is None or device.info.device_id != port.serial:
                device = SerialTab5(port)
            current[port] = device
        self._handles = current
        return tuple(current.values())
