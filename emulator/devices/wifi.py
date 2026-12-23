"""Offline Wi-Fi service advertisements and request/reply datagrams. No sockets."""

import json
import secrets
import time
from dataclasses import dataclass
from ipaddress import IPv4Address
from typing import Callable, Iterable

from . import DeviceError
from ._protocol import MODEL, ProtocolTab5, valid_serial


Address = tuple[str, int]
MAX_DATAGRAM = 4096


@dataclass(eq=False)
class SimulatedEndpoint:
    """One association. Renew expires_at in place, replace on reconnection."""

    serial: str
    address: Address
    expires_at: float
    respond: Callable[[bytes], tuple[Address, bytes] | None]
    model: str = MODEL
    online: bool = True

    def available(self, now):
        return self.online and self.model == MODEL and now < self.expires_at


def valid_address(address):
    if not isinstance(address, tuple) or len(address) != 2:
        return False
    host, port = address
    if not isinstance(host, str) or type(port) is not int or not 1 <= port <= 65535:
        return False
    try:
        ip = IPv4Address(host)
    except ValueError:
        return False
    return not (ip.is_multicast or ip.is_unspecified or ip.is_loopback or ip.is_reserved)


class WifiTab5(ProtocolTab5):
    def __init__(self, endpoint, clock):
        super().__init__(endpoint.serial, session=secrets.token_hex(12))
        self._endpoint = endpoint
        self._address = endpoint.address
        self._clock = clock

    @property
    def connected(self):
        return (
            self._endpoint.available(self._clock())
            and self._endpoint.address == self._address
            and self._endpoint.serial == self.info.device_id
        )

    def _exchange(self, request):
        response = self._endpoint.respond(json.dumps(request).encode())
        self._check_link()
        if response is None:
            raise TimeoutError()
        if not isinstance(response, tuple) or len(response) != 2:
            raise DeviceError("invalid_response")
        source, payload = response
        if source != self._address or not valid_address(source):
            raise DeviceError("invalid_response")
        if not isinstance(payload, bytes) or len(payload) > MAX_DATAGRAM:
            raise DeviceError("invalid_response")
        return payload


class WifiDiscovery:
    """Enumerate injected advertisements without sending discovery packets."""

    def __init__(self, endpoints: Callable[[], Iterable[SimulatedEndpoint]], clock=time.monotonic):
        self._endpoints = endpoints
        self._clock = clock
        self._handles = {}

    def __call__(self):
        current = {}
        addresses = set()
        now = self._clock()
        for endpoint in self._endpoints():
            if not endpoint.available(now) or not valid_serial(endpoint.serial):
                continue
            if not valid_address(endpoint.address):
                continue
            if endpoint.address in addresses:
                raise DeviceError("ambiguous_endpoint")
            addresses.add(endpoint.address)
            device = self._handles.get(endpoint)
            if device is None or not device.connected:
                device = WifiTab5(endpoint, self._clock)
            current[endpoint] = device
        self._handles = current
        return tuple(current.values())
