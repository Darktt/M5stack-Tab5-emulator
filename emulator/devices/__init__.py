"""Read-only device selection. Providers supply stable handles per connection."""

from dataclasses import dataclass
from typing import Callable, Iterable, Protocol


@dataclass(frozen=True)
class DeviceInfo:
    device_id: str
    model: str
    virtual: bool


class Device(Protocol):
    info: DeviceInfo

    @property
    def connected(self) -> bool:
        ...

    @property
    def capabilities(self) -> frozenset[str]:
        ...

    def read(self, channel: str) -> dict:
        """Raise ConnectionError on link loss, DeviceError on a failed check."""
        ...


class DeviceError(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class VirtualTab5:
    """Expose only telemetry from an existing RuntimeManager or Lab snapshot."""

    capabilities = frozenset({"gpio", "imu", "touch"})
    connected = True

    def __init__(self, snapshot: Callable[[], dict]):
        self._snapshot = snapshot
        device = snapshot()["device"]
        self.info = DeviceInfo(device["device_id"], device["model"], True)

    def read(self, channel):
        if channel not in self.capabilities:
            raise DeviceError("unsupported")
        value = self._snapshot()[channel]
        if value is None:
            raise DeviceError("failed")
        return value


class DeviceSession:
    """Synchronous, explicit selection. Discovery never selects a device."""

    def __init__(self, provider: Callable[[], Iterable[Device]]):
        self._provider = provider
        self._selection = object()
        self._selected = None
        self._state = "not_selected"

    def _available(self):
        devices = {}
        try:
            for device in self._provider():
                if not device.connected:
                    continue
                key = device.info.device_id
                if not isinstance(key, str) or not key.strip() or key in devices:
                    raise DeviceError("invalid_device_id")
                devices[key] = device
        except OSError as exc:
            self.disconnect()
            raise DeviceError("disconnected" if isinstance(exc, ConnectionError) else "failed") from exc
        except DeviceError:
            self.disconnect()
            raise
        # A replacement with the same public ID still needs explicit selection.
        if self._selected is not None:
            if devices.get(self._selected.info.device_id) is not self._selected:
                self.disconnect()
        return devices

    def discover(self):
        return tuple(device.info for device in self._available().values())

    def select(self, device_id):
        # Failed selection must not leave commands bound to the previous target.
        self._selection = object()
        self._selected = None
        self._state = "not_selected"
        device = self._available().get(device_id)
        if device is None:
            raise DeviceError("not_found")
        self._selected = device
        self._state = "connected"
        return device.info

    def disconnect(self):
        self._selection = object()
        self._selected = None
        self._state = "disconnected"

    def status(self):
        if self._selected is not None:
            self._available()
        return {
            "state": self._state,
            "device_id": self._selected.info.device_id if self._selected is not None else None,
        }

    def _current(self):
        if self._selected is not None:
            self._available()
        if self._selected is None:
            raise DeviceError(self._state)
        return self._selected

    def _query(self, operation):
        device = self._current()
        try:
            result = operation(device)
        except ConnectionError as exc:
            self.disconnect()
            raise DeviceError("disconnected") from exc
        except OSError as exc:
            raise DeviceError("failed") from exc
        # Discard a late result if the connection disappeared during the read.
        if self._current() is not device:
            raise DeviceError("disconnected")
        return result

    def capabilities(self):
        return self._query(lambda device: device.capabilities)

    def read(self, channel):
        if channel not in self.capabilities():
            raise DeviceError("unsupported")
        return self._query(lambda device: device.read(channel))
