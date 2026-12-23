"""Shared read-only request protocol for simulated Tab5 transports."""

import json
import re

from . import DeviceError, DeviceInfo


MODEL = "M5Stack Tab5"
CHANNELS = frozenset({"imu", "gpio", "touch"})


def valid_serial(serial):
    return isinstance(serial, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", serial) is not None


class ProtocolTab5:
    def __init__(self, serial, *, session=None):
        self._session = session
        self.info = DeviceInfo(serial, MODEL, False)
        self._sequence = 0
        self._channels = None

    def _exchange(self, request):
        raise NotImplementedError

    def _check_link(self):
        if not self.connected:
            raise ConnectionError()

    def _request(self, operation, **params):
        self._check_link()
        self._sequence += 1
        header = {"version": 1, "seq": self._sequence, "op": operation}
        if self._session is not None:
            header["session"] = self._session
        try:
            buffer = self._exchange({**header, **params})
            self._check_link()
        except ConnectionError:
            self._channels = None
            raise
        try:
            reply = json.loads(buffer.decode("utf-8"))
        except (ValueError, RecursionError) as exc:
            raise DeviceError("invalid_response") from exc
        if not isinstance(reply, dict) or any(
            type(reply.get(k)) is not type(v) or reply[k] != v for k, v in header.items()
        ):
            raise DeviceError("invalid_response")
        if reply.get("serial") != self.info.device_id or reply.get("model") != MODEL:
            self._channels = None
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
