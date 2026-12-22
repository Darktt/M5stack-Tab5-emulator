"""Public numeric telemetry only. RuntimeManager serializes updates and snapshots."""

import re
import secrets
from copy import deepcopy

DEFAULT_INPUT = "0 0 0 0 0 1 0 0 0 " + "-1 " * 55


def valid(data):
    if not isinstance(data, str) or not data.isascii() or len(data) > 2048:
        return False
    v = data.split()
    try:
        return (
            len(v) == 64
            and v[0] in ("0", "1")
            and 0 <= int(v[1]) < 1280
            and 0 <= int(v[2]) < 720
            and all(abs(float(x)) <= 2000 for x in v[3:9])
            and all(x in ("0", "1", "-1") for x in v[9:])
        )
    except ValueError:
        return False


class HardwareState:
    def __init__(self):
        self.session_id = secrets.token_hex(16)
        self.revision = 0
        self.input_revision = 0
        self.output_pins = []
        self.last_input = None
        self.imu = self.touch = None
        self.gpio = {"inputs": {}, "outputs": {}}
        self.reset()

    def reset(self):
        self.status = "idle"
        self.language = self.run_id = None
        self.gpio["outputs"] = {}
        if self.touch and self.touch["pressed"]:
            v = self.last_input.split()
            v[0] = "0"
            self.inputs(" ".join(v))
        self.revision += 1

    def begin(self, run_id, language, initial):
        self.gpio["outputs"] = {}
        self.revision += 1
        self.run_id = run_id
        self.language = language
        self.status = "starting"
        self.inputs(initial)

    def started(self):
        self.status = "running"
        self.revision += 1

    def inputs(self, data, output_pins=None):
        v = data.split()
        config = self.output_pins if output_pins is None else output_pins
        config = [n for n in config if v[9 + n] == "-1"]
        touch = {"pressed": v[0] == "1", "x": int(v[1]), "y": int(v[2])}
        imu = {
            "accel_g": list(map(float, v[3:6])),
            "gyro_dps": list(map(float, v[6:9])),
        }
        inputs = {str(i): int(value) for i, value in enumerate(v[9:]) if value != "-1"}
        if (self.touch, self.imu, self.gpio["inputs"], self.output_pins) == (
            touch,
            imu,
            inputs,
            config,
        ):
            return
        self.input_revision += 1
        self.last_input = " ".join(v)
        self.output_pins = config
        self.touch = touch
        self.imu = imu
        self.gpio["inputs"] = inputs
        self.revision += 1

    def output(self, line):
        match = re.fullmatch(rb"@p ([0-9]{1,2}) ([01])", line.rstrip(b"\r\n"))
        if match and int(match[1]) < 55:
            pin, value = str(int(match[1])), int(match[2])
            if self.gpio["outputs"].get(pin) != value:
                self.gpio["outputs"][pin] = value
                self.revision += 1
                return pin, value

    def snapshot(self, cpp, micro):
        return deepcopy(
            {
                "device": {
                    "session_id": self.session_id,
                    "device_id": "tab5-0",
                    "model": "M5Stack Tab5",
                    "virtual": True,
                },
                "capabilities": {
                    "read_only": True,
                    "cpp17": cpp,
                    "python": "MicroPython" if micro else "CPython compatibility",
                    "execute": False,
                    "edit": False,
                    "screenshot": False,
                },
                "status": {
                    "state": self.status,
                    "language": self.language,
                    "run_id": self.run_id,
                },
                "state_revision": self.revision,
                "input_revision": self.input_revision,
                "output_pins": self.output_pins,
                "gpio": self.gpio,
                "imu": self.imu,
                "touch": self.touch,
                "display": {"width": 1280, "height": 720, "orientation": "landscape"},
            }
        )
