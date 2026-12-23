"""Offline USB Serial model. Only explicitly supplied in-memory ports exist."""

import json
import re
from dataclasses import dataclass
from typing import Callable, Iterable

from . import DeviceError, DeviceInfo


MODEL = "M5Stack Tab5"
CHANNELS = frozenset({"imu", "gpio", "touch"})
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


class SerialTab5:
    def __init__(self, port):
        self._port = port
        self.info = DeviceInfo(port.serial, MODEL, False)
        self._sequence = 0
        self._channels = None

    @property
    def connected(self):
        return self._port.connected

    def _check_link(self):
        if not self.connected:
            raise ConnectionError()

    def _request(self, operation, **params):
        self._check_link()
        self._sequence += 1
        header = {"version": 1, "seq": self._sequence, "op": operation}
        wire = json.dumps({**header, **params}).encode() + b"\n"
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
        try:
            reply = json.loads(buffer.decode("utf-8"))
        except (ValueError, RecursionError) as exc:
            raise DeviceError("invalid_response") from exc
        if not isinstance(reply, dict) or any(
            type(reply.get(k)) is not type(v) or reply[k] != v for k, v in header.items()
        ):
            raise DeviceError("invalid_response")
        if reply.get("serial") != self.info.device_id or reply.get("model") != MODEL:
            raise ConnectionError("Device identity changed")
        return reply.get("data")

    @property
    def capabilities(self):
        # Discovery uses descriptors only. Verify the peer after explicit selection.
        self._check_link()
        if self._channels is None:
            data = self._request("identify")
            if not isinstance(data, list) or not all(isinstance(c, str) for c in data):
                raise DeviceError("invalid_response")
            self._channels = CHANNELS.intersection(data)
        return self._channels

    def read(self, channel):
        if channel not in self.capabilities:
            raise DeviceError("unsupported")
        data = self._request("read", channel=channel)
        if not isinstance(data, dict):
            raise DeviceError("invalid_response")
        return data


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
            if not isinstance(port.serial, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", port.serial):
                continue
            device = self._handles.get(port)
            if device is None or device.info.device_id != port.serial:
                device = SerialTab5(port)
            current[port] = device
        self._handles = current
        return tuple(current.values())
