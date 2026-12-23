"""One volatile, explicitly enabled AI session. No editor or personal project references."""

import math
import subprocess
import threading
import time

from emulator.core.events import Events
from emulator.core.state import DEFAULT_INPUT, HardwareState
from emulator.hardware.display import FrameBuffer
from emulator.sandbox.docker import Docker, Job


class Lab:
    def __init__(self):
        self.backend = Docker()
        self.lock = threading.RLock()
        self.state = HardwareState()
        self.session_id = self.state.session_id
        self.state.inputs(DEFAULT_INPUT)
        self.events = Events(self.lock, self.state)
        self.code = ""
        self.language = "cpp"
        self.last = None
        self._reset_display()
        self.job = None
        self.thread = None
        self.sequence = 0
        self.closed = False
        self.events.publish("device.started", "core")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        with self.lock:
            self.closed = True
            self._reset_display()
            if self.job:
                self.job.cancel.set()
        if self.thread:
            self.thread.join()
        self.backend.close()

    def snapshot(self, after=None):
        with self.lock:
            if after is not None:
                return self.events.read(after, self.snapshot)
            state = self.state.snapshot(True, True)
            state["capabilities"].update(
                read_only=False,
                edit=True,
                compile=True,
                execute=True,
                screenshot=True,
                sandbox=True,
                workspace="ai",
                hardware_input=True,
                events=True,
                backend="docker-linux",
                limits={
                    "source_bytes": 100000,
                    "compile_seconds": 30,
                    "run_seconds": 120,
                    "output_bytes": 4194304,
                    "memory_mib": 512,
                    "pids": 32,
                    "cpus": 1,
                },
            )
            state["display"].update(
                run_id=self.display_run, frame_id=self.frame_id
            )
            state.update(
                cursor=self.events.sequence,
                code_revision=self.events.code_revision,
                last_result=self.last,
            )
            return state

    def capture_screen(self, run_id):
        with self.lock:
            if self.closed or run_id != self.display_run:
                raise ValueError("Not the latest display run")
            if self.frame_id is None:
                raise ValueError("No display frame for this run")
            return self.snapshot()["display"], self.frame.png()

    def _reset_display(self, run_id=None):
        self.frame = None
        self.frame_id = None
        self.display_run = run_id

    def get_code(self):
        with self.lock:
            return {
                "language": self.language,
                "code": self.code,
                "code_revision": self.events.code_revision,
            }

    def _check(self, revision):
        if self.closed or self.job:
            raise ValueError("Stop the current job first")
        if revision != self.events.code_revision:
            raise ValueError(
                f"Revision conflict: current code_revision is {self.events.code_revision}"
            )

    def set_code(self, language, code, revision):
        with self.lock:
            self._check(revision)
            if (
                language not in ("cpp", "py")
                or not code.strip()
                or len(code.encode()) > 100000
                or "\0" in code
            ):
                raise ValueError("Use cpp or py and 1–100000 UTF-8 bytes")
            self.language, self.code = language, code
            self.events.code_revision += 1
            self.last = None
            self._reset_display()
            self.events.publish("editor.changed", "ai")
            return {"language": language, "code_revision": self.events.code_revision}

    def start(self, action, revision):
        with self.lock:
            self._check(revision)
            if action not in ("compile", "run") or not self.code:
                raise ValueError("Set test code first")
            self.sequence += 1
            run = self.sequence
            self.last = None
            self._reset_display(run if action == "run" else None)
            self.job = Job(self.backend)
            ready = threading.Event()
            request = {
                "action": action,
                "language": self.language,
                "code": self.code,
                "pins": self.state.last_input,
            }
            self.state.begin(run, self.language, self.state.last_input)
            self.events.publish(
                "runtime.starting", "ai", action=action, language=self.language
            )
            self.thread = threading.Thread(
                target=self._work,
                args=(self.job, request, run, revision, ready),
                daemon=True,
            )
            self.thread.start()
        ready.wait()
        with self.lock:
            return self.last or {
                "status": "running",
                "run_id": run,
                "code_revision": revision,
                "cursor": self.events.sequence,
            }

    def _work(self, job, request, run, revision, ready):
        def notify(msg):
            with self.lock:
                if job.cancel.is_set():
                    return
                if msg["type"] == "started":
                    self.state.started()
                    self.events.publish(
                        "runtime.started", "runtime", language=self.language
                    )
                    ready.set()
                elif msg["type"] == "display":
                    if self.frame is None:
                        self.frame = FrameBuffer(request["language"])
                    updated = False
                    for record in msg["records"]:
                        updated = self.frame.feed(record) or updated
                    if updated:
                        self.frame_id = (self.frame_id or 0) + 1
                        self.state.revision += 1
                        self.events.publish(
                            "display.updated",
                            "runtime",
                            run_id=run,
                            frame_id=self.frame_id,
                        )
                else:
                    result = self.state.output(
                        f"@p {msg['pin']} {msg['value']}".encode()
                    )
                    if result:
                        self.events.publish(
                            "gpio.changed",
                            "runtime",
                            pin=int(result[0]),
                            value=result[1],
                        )

        outcome = {"type": "error", "phase": "sandbox", "reason": "unavailable"}
        try:
            outcome = job.execute(request, notify)
        except (OSError, subprocess.SubprocessError):
            pass
        finally:
            with self.lock:
                if self.state.status == "stopping":
                    status = "stopped"
                elif outcome["type"] == "done":
                    status = (
                        "compiled" if request["action"] == "compile" else "completed"
                    )
                else:
                    status = "error"
                    self.events.publish(
                        "compiler.error"
                        if outcome["phase"] == "compile"
                        else "runtime.error",
                        "runtime",
                        reason=outcome["reason"],
                    )
                result = {
                    "status": status,
                    "run_id": run,
                    "code_revision": revision,
                    "outputs": dict(self.state.gpio["outputs"]),
                }
                if status == "error":
                    result["error"] = {k: v for k, v in outcome.items() if k != "type"}
                self.state.reset()
                self.events.publish(
                    "runtime.stopped", "runtime", run_id=run, reason=status
                )
                self.last = {**result, "cursor": self.events.sequence}
                self.job = None
                ready.set()

    def stop(self, run_id):
        with self.lock:
            if not self.job or self.state.run_id != run_id:
                raise ValueError("Not the current run")
            self.state.status = "stopping"
            self.job.cancel.set()
            thread = self.thread
        thread.join()
        return self.last

    def _input(self, values, kind, config=None, **data):
        if self.closed or self.state.status == "stopping":
            raise ValueError("Session stopping")
        text = " ".join(values)
        if self.job:
            if self.job.inputs.full():
                raise ValueError("Input queue full")
            self.job.inputs.put_nowait(text)
        self.state.inputs(text, config)
        self.events.publish(kind, "ai", **data)
        return {
            "cursor": self.events.sequence,
            "input_revision": self.state.input_revision,
            "run_id": self.state.run_id,
        }

    def gpio(self, pin, value, mode=None):
        with self.lock:
            if not 0 <= pin <= 54 or value not in (0, 1):
                raise ValueError("Invalid pin or level")
            v = self.state.last_input.split()
            outputs = set(self.state.output_pins)
            if mode is None:
                if v[9 + pin] == "-1":
                    raise ValueError("Configure this pin as input first")
                mode = "input"
            if mode == "input":
                outputs.discard(pin)
                v[9 + pin] = str(value)
            elif mode in ("output", "remove"):
                if value:
                    raise ValueError("Only the running program can drive output")
                if mode == "output":
                    outputs.add(pin)
                else:
                    outputs.discard(pin)
                v[9 + pin] = "-1"
            else:
                raise ValueError("Invalid direction")
            return self._input(
                v,
                "gpio.changed",
                sorted(outputs),
                pin=pin,
                mode=mode,
                level=value if mode == "input" else None,
            )

    def imu(self, gyro, x, y, z):
        with self.lock:
            if not all(
                math.isfinite(n) and abs(n) <= (360 if gyro else 2) for n in (x, y, z)
            ):
                raise ValueError("Acceleration ±2 g, angular velocity ±360 deg/s")
            values = self.state.last_input.split()
            offset = 6 if gyro else 3
            values[offset : offset + 3] = map(str, (x, y, z))
            return self._input(
                values,
                "imu.changed",
                axis="gyro_dps" if gyro else "accel_g",
                xyz=[x, y, z],
            )

    def touch(self, x=None, y=None):
        with self.lock:
            v = self.state.last_input.split()
            if x is None:
                v[0] = "0"
            else:
                if not 0 <= x < 1280 or not 0 <= y < 720:
                    raise ValueError("Outside display")
                v[:3] = ["1", str(x), str(y)]
            return self._input(
                v, "touch.changed", pressed=x is not None, x=int(v[1]), y=int(v[2])
            )

    def tap(self, x, y, duration_ms):
        if not 20 <= duration_ms <= 2000:
            raise ValueError("Invalid duration")
        pressed = self.touch(x, y)
        try:
            time.sleep(duration_ms / 1000)
        finally:
            self.touch()
        return pressed

    def wait_gpio(self, run_id, pin, value, after, timeout_ms):
        if not 0 <= pin <= 54 or value not in (0, 1) or not 0 <= timeout_ms <= 10000:
            raise ValueError("Invalid GPIO, level or timeout")
        deadline = time.monotonic() + timeout_ms / 1000
        with self.events.changed:
            while True:
                if (
                    after < self.events.sequence - len(self.events.history)
                    or after > self.events.sequence
                ):
                    return {
                        "matched": False,
                        "reason": "invalid_cursor",
                        "cursor": self.events.sequence,
                    }
                for event in self.events.history:
                    if (
                        event["seq"] > after
                        and event["run_id"] == run_id
                        and event["source"] == "runtime"
                        and event["type"] == "gpio.changed"
                        and event["data"] == {"pin": pin, "value": value}
                    ):
                        return {
                            "matched": True,
                            "cursor": event["seq"],
                            "run_id": run_id,
                        }
                if self.state.run_id != run_id:
                    return {"matched": False, "reason": "not_running"}
                left = deadline - time.monotonic()
                if left <= 0:
                    return {"matched": False, "reason": "timeout"}
                self.events.changed.wait(left)
