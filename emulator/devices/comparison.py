"""Read selected simulated hardware and compare against one emulator snapshot."""

from copy import deepcopy
from dataclasses import dataclass
from math import isclose, isfinite

from . import DeviceError, DeviceInfo, DeviceSession
from ._protocol import valid_serial


CHANNELS = ("gpio", "imu", "touch")
PINS = frozenset(map(str, range(55)))


class HardwareError(DeviceError):
    def __init__(self, channel, reason):
        super().__init__(reason)
        self.channel = channel


@dataclass(frozen=True)
class Difference:
    field: str
    expected: int | float | bool | None
    actual: int | float | bool | None
    tolerance: float = 0


@dataclass(frozen=True)
class Reading:
    device: DeviceInfo
    gpio: dict
    imu: dict
    touch: dict
    state_revision: int | None


@dataclass(frozen=True)
class Comparison:
    reading: Reading
    differences: tuple[Difference, ...]

    @property
    def matched(self):
        return not self.differences


def _number(value):
    return type(value) is int or (type(value) is float and isfinite(value))


def _valid(channel, data):
    if not isinstance(data, dict):
        return False
    if channel == "gpio":
        return set(data) == {"inputs", "outputs"} and all(
            isinstance(levels, dict) and levels.keys() <= PINS
            and all(type(v) is int and v in (0, 1) for v in levels.values())
            for levels in data.values()
        )
    if channel == "imu":
        return set(data) == {"accel_g", "gyro_dps"} and all(
            isinstance(vector, list) and len(vector) == 3
            and all(_number(v) and abs(v) <= 2000 for v in vector)
            for vector in data.values()
        )
    return (
        set(data) == {"pressed", "x", "y"} and type(data["pressed"]) is bool
        and type(data["x"]) is int and 0 <= data["x"] < 1280
        and type(data["y"]) is int and 0 <= data["y"] < 720
    )


def read_hardware(session: DeviceSession, *, run_id=None) -> Reading:
    """Read all three channels or fail without returning a partial result."""
    if run_id is not None and not valid_serial(run_id):
        raise HardwareError("select", "invalid_run_id")
    channel = "select"
    selection = session._selection
    try:
        device = session._current()
        channel = "identify"
        available = session.capabilities()
        if session._selection is not selection:
            raise HardwareError(channel, "selection_changed")
        for channel in CHANNELS:
            if channel not in available:
                raise HardwareError(channel, "unsupported")

        values = {}
        revision = None
        for channel in CHANNELS:
            data = session.read(channel)
            if session._selection is not selection:
                raise HardwareError(channel, "selection_changed")
            if not isinstance(data, dict):
                raise HardwareError(channel, "invalid_response")
            # Peers may include a shared sample revision with each channel.
            data = data.copy()
            if run_id is not None and data.pop("run_id", None) != run_id:
                raise HardwareError(channel, "run_changed")
            sample = data.get("state_revision")
            if "state_revision" in data and (type(sample) is not int or sample < 0):
                raise HardwareError(channel, "invalid_response")
            data.pop("state_revision", None)
            if not values:
                revision = sample
            elif sample != revision:
                raise HardwareError(channel, "state_changed")
            if not _valid(channel, data):
                raise HardwareError(channel, "invalid_response")
            values[channel] = deepcopy(data)
        return Reading(device.info, **values, state_revision=revision)
    except HardwareError:
        raise
    except DeviceError as exc:
        reason = "timeout" if isinstance(exc.__cause__, TimeoutError) else exc.reason
        raise HardwareError(channel, reason) from exc


def compare_hardware(
    session: DeviceSession, snapshot: dict, *, run_id=None, accel_tol=0, gyro_tol=0
) -> Comparison:
    """Absolute per-axis tolerances in g and degrees/second. Exact by default."""
    for tolerance in (accel_tol, gyro_tol):
        if not _number(tolerance) or not 0 <= tolerance <= 4000:
            raise HardwareError("imu", "invalid_tolerance")
    expected = {}
    for channel in CHANNELS:
        if not isinstance(snapshot, dict) or not _valid(channel, snapshot.get(channel)):
            raise HardwareError(channel, "invalid_reference")
        expected[channel] = deepcopy(snapshot[channel])

    if run_id is not None:
        status = snapshot.get("status")
        if not isinstance(status, dict) or status.get("run_id") != run_id:
            raise HardwareError("reference", "run_changed")
    reading = read_hardware(session, run_id=run_id)
    differences = []
    for direction in ("inputs", "outputs"):
        left, right = expected["gpio"][direction], reading.gpio[direction]
        for pin in sorted(left.keys() | right.keys(), key=int):
            if left.get(pin) != right.get(pin):
                differences.append(Difference(f"gpio.{direction}.{pin}", left.get(pin), right.get(pin)))

    for field, tolerance in (("accel_g", accel_tol), ("gyro_dps", gyro_tol)):
        for axis, left, right in zip("xyz", expected["imu"][field], reading.imu[field]):
            if not isclose(left, right, rel_tol=0, abs_tol=tolerance):
                differences.append(Difference(f"imu.{field}.{axis}", left, right, tolerance))

    left, right = expected["touch"], reading.touch
    if left["pressed"] != right["pressed"]:
        differences.append(Difference("touch.pressed", left["pressed"], right["pressed"]))
    elif left["pressed"]:
        for coord in ("x", "y"):
            if left[coord] != right[coord]:
                differences.append(Difference(f"touch.{coord}", left[coord], right[coord]))
    return Comparison(reading, tuple(differences))
