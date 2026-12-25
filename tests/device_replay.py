"""Replay trusted Arduino C++ and MicroPython fixtures over in-memory device transports."""

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from emulator.core.state import HardwareState
from emulator.devices import DeviceError, DeviceSession
from emulator.devices.comparison import HardwareError, compare_hardware
from emulator.devices.deployment import DeploymentError, simulate_deployment
from emulator.devices.serial_monitor import SerialLog, SerialMonitor
from tests.deployment_peer import FLASH, UPLOAD, Peer


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "UsbReplay"


@dataclass(frozen=True)
class Scenario:
    name: str
    expected_g54: int
    accel_x: float = 0.75
    g53: int = 1
    pressed: bool = True
    x: int = 640
    y: int = 360
    gyro: tuple[int, int, int] = (10, 20, -30)

    @property
    def pins(self):
        values = (int(self.pressed), self.x, self.y, self.accel_x, -0.5, 1, *self.gyro)
        return " ".join(map(str, (*values, *([-1] * 53), self.g53, -1)))


INITIAL = Scenario("initial", 1)


@dataclass(frozen=True)
class Fixture:
    language: str
    operation: str
    target: str
    payload: bytes
    executable: Path | None = None


def fixture_output(fixture, pins):
    # Execute only the trusted local build or fixed script, never bytes from the peer.
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root / "pins").write_text(pins, encoding="ascii")
        if fixture.language == "cpp":
            command = [str(fixture.executable)]
        else:
            for name in ("M5.py", "machine.py"):
                shutil.copy(ROOT / "source" / name, root)
            (root / "main.py").write_bytes(fixture.payload)
            runtime = shutil.which(os.getenv("MICROPYTHON", "micropython")) or sys.executable
            command = [runtime, "main.py"]
            if runtime == sys.executable:
                command.insert(1, "-B")
        try:
            result = subprocess.run(command, cwd=root, capture_output=True, timeout=5)
        except subprocess.TimeoutExpired as exc:
            raise DeviceError("timeout") from exc
        except OSError as exc:
            raise DeviceError("runtime_failed") from exc
        if result.returncode:
            raise DeviceError("runtime_failed")
        return result.stdout.splitlines()


class ReplayPeer(Peer):
    def __init__(self, fixture):
        super().__init__("fixture")
        self.fixture = fixture
        self.features = [fixture.operation, "serial_monitor", "gpio", "imu", "touch"]
        self.generation = 0
        self.log = None
        self.fault = None

    def start(self, receipt, pins):
        fixture = self.fixture
        if (receipt.device.device_id != self.serial or receipt.operation != fixture.operation
                or receipt.target != fixture.target
                or receipt.sha256 != hashlib.sha256(fixture.payload).hexdigest()
                or self.files.get(fixture.target) != fixture.payload):
            raise DeviceError("fixture_mismatch")
        self.generation += 1
        run = f"run-{self.generation}"
        log = SerialLog(run, fixture.language)
        output = None
        sample = None
        for line in fixture_output(fixture, pins):
            if line.startswith(b"@p 54 "):
                output = int(line.split()[2])
                continue
            if line.startswith(b"{"):
                sample = json.loads(line)
            log.feed(line + b"\n")
        if output is None or sample is None:
            raise DeviceError("missing_output")
        log.finish(failed=self.fault == "runtime")
        self.log = log
        self.channels = {
            "gpio": {"inputs": {"53": sample["input"]}, "outputs": {"54": output}},
            "imu": sample["imu"], "touch": sample["touch"],
        }
        return run

    def process(self, req):
        op = req["op"]
        if op == "chunk" and self.fault == "partial_flash" and req["offset"] > 0:
            self.port.connected = self.endpoint.online = False
            raise ConnectionError()
        if op == "serial_status":
            info = self.log.describe()
            if self.fault == "wrong_language":
                info["language"] = "py"
            if self.fault == "old_log":
                info["run_id"] = f"run-{self.generation - 1}"
            return info
        if op == "serial_logs":
            page = self.log.read(req["run_id"], req["after"])
            if self.fault == "restart" and req["after"]:
                return {"error": "run_changed"}
            return page
        if op == "read":
            channel = req["channel"]
            data = dict(self.channels[channel], run_id=self.log.run_id, state_revision=self.generation)
            if self.fault == "no_revision":
                del data["state_revision"]
            if channel == "imu":
                if self.fault == "old_sample":
                    data["run_id"] = f"run-{self.generation - 1}"
                if self.fault == "mixed":
                    data["state_revision"] += 1
                if self.fault == "unplug":
                    self.port.connected = self.endpoint.online = False
            if channel == "touch" and self.fault == "mismatch":
                data["x"] += 1
            return data
        return super().process(req)


def replay(session, peer, *, approve_deploy, approve_logs, include_readings=False,
           scenario=INITIAL, accel_tol=0, gyro_tol=0):
    """Optionally retain validated telemetry for comparisons, never raw logs or payloads."""
    report = {"deployment": "pending", "execution": "pending", "comparison": "pending"}
    if include_readings:
        report["scenario"] = scenario.name
    stage = "select"
    monitor = None
    try:
        if peer.serial not in [device.device_id for device in session.discover()]:
            raise DeviceError("not_found")
        session.select(peer.serial)
        stage = "capabilities"
        if not {"gpio", "imu", "touch"} <= session.capabilities():
            raise DeviceError("unsupported")
        stage = "deployment"
        fixture = peer.fixture
        receipt = simulate_deployment(session, fixture.operation, fixture.payload, approve=approve_deploy)
        report["deployment"] = "verified"
        stage = "start"
        run = peer.start(receipt, scenario.pins)
        report["run_id"] = run

        def authorize(stream):
            if stream.device != receipt.device or stream.run_id != run or stream.language != fixture.language:
                raise DeviceError("run_changed")
            return approve_logs(stream)

        stage = "monitor"
        monitor = SerialMonitor(session, approve=authorize)
        lines = []
        for _ in range(3):
            page = monitor.read()
            if page.dropped:
                raise DeviceError("log_overflow")
            lines.extend(page.lines)
            if page.eof:
                if page.failure:
                    raise DeviceError(page.failure)
                break
        else:
            raise DeviceError("timeout")
        if len(lines) != 3 or lines[0] != "start" or lines[-1] != "done":
            raise DeviceError("unexpected_output")
        try:
            sample = json.loads(lines[1])
        except ValueError as exc:
            raise DeviceError("unexpected_output") from exc
        if not isinstance(sample, dict) or set(sample) != {"input", "imu", "touch"}:
            raise DeviceError("unexpected_output")
        expected = HardwareState()
        expected.begin(run, fixture.language, scenario.pins)
        expected.output(f"@p 54 {scenario.expected_g54}".encode())
        snapshot = expected.snapshot(True, True)
        if sample != {"input": scenario.g53, "imu": snapshot["imu"], "touch": snapshot["touch"]}:
            raise DeviceError("unexpected_sample")
        report["execution"] = "completed"

        stage = "hardware"
        result = compare_hardware(session, snapshot, run_id=run,
                                  accel_tol=accel_tol, gyro_tol=gyro_tol)
        if result.reading.state_revision is None:
            raise DeviceError("missing_revision")
        if include_readings:
            report["imu_tolerances"] = {"accel_g": accel_tol, "gyro_dps": gyro_tol}
            reading = result.reading
            report["readings"] = {
                "gpio": reading.gpio, "imu": reading.imu, "touch": reading.touch,
            }
        stage = "compare"
        if not result.matched:
            report["comparison"] = "mismatch"
            report["differences"] = result.differences
            raise DeviceError("mismatch")
        report["comparison"] = "matched"
    except DeviceError as error:
        if isinstance(error, DeploymentError):
            stage = "deployment." + error.stage
            report["deployment"] = "unknown" if error.outcome_unknown else "failed"
        if isinstance(error, HardwareError):
            stage = "hardware." + error.channel
        if error.reason == "runtime_failed":
            report["execution"] = "failed"
        report.update(stage=stage, reason=error.reason)
    finally:
        if monitor is not None:
            monitor.close()
        session.disconnect()
    return report


class ReplayCases:
    def setUp(self):
        self.peer = ReplayPeer(self.fixture)
        self.other = Peer("other")
        self.peers = [self.other, self.peer]
        self.session = DeviceSession(self.discovery())
        self.approvals = []

    def play(self, deploy=True, logs=True):
        def approve_deploy(plan):
            self.assertEqual(plan.target, self.fixture.target)
            self.assertEqual(plan.device.device_id, "fixture")
            self.assertEqual(plan.sha256, hashlib.sha256(self.fixture.payload).hexdigest())
            self.approvals.append(plan.operation)
            return deploy

        def approve_logs(stream):
            self.assertEqual(stream.language, self.fixture.language)
            self.approvals.append(stream.run_id)
            return logs

        result = replay(self.session, self.peer, approve_deploy=approve_deploy, approve_logs=approve_logs)
        self.assertEqual(self.session.status()["state"], "disconnected")
        self.assertFalse(self.other.calls)
        return result

    def failure(self, stage, reason, **options):
        result = self.play(**options)
        self.assertEqual((result.get("stage"), result.get("reason")), (stage, reason), result)
        self.assertNotEqual(result["comparison"], "matched")
        return result

    def test_two_complete_runs(self):
        for n in (1, 2):
            report = self.play()
            self.assertEqual(report, {
                "deployment": "verified", "execution": "completed",
                "comparison": "matched", "run_id": f"run-{n}",
            })
            self.assertEqual(self.peer.calls.count("finish"), n)
            self.assertEqual(self.peer.calls.count("serial_logs"), 2 * n)
            self.assertEqual(self.peer.calls.count("read"), 3 * n)
        self.assertEqual(self.approvals, [
            self.fixture.operation, "run-1", self.fixture.operation, "run-2",
        ])

    def test_missing_capability_stops_before_deployment(self):
        self.peer.features.remove("imu")
        self.failure("capabilities", "unsupported")
        self.assertEqual(self.peer.calls, ["identify"])
        self.assertFalse(self.approvals)

    def test_deployment_denied(self):
        self.failure("deployment.authorize", "denied", deploy=False)
        self.assertNotIn("begin", self.peer.calls)
        self.assertEqual(self.approvals, [self.fixture.operation])

    def test_monitor_denied_after_verified_deployment(self):
        result = self.failure("monitor", "denied", logs=False)
        self.assertEqual(result["deployment"], "verified")
        self.assertNotIn("serial_logs", self.peer.calls)
        self.assertNotIn("read", self.peer.calls)

    def test_missing_receipt_stops_without_retry(self):
        self.peer.fail = "finish", "lost_ack"
        result = self.failure("deployment.verify", "timeout")
        self.assertEqual(result["deployment"], "unknown")
        self.assertIn(self.fixture.target, self.peer.files)
        self.assertEqual(self.peer.generation, 0)
        self.assertEqual(self.peer.calls.count("finish"), 1)
        self.assertEqual(self.peer.calls[-1], "finish")

    def test_disconnect_during_deployment(self):
        self.peer.fail = "chunk", "disconnect"
        self.failure("deployment.transfer", "disconnected")
        self.assertFalse(self.peer.files)
        self.assertEqual(self.peer.calls[-1], "chunk")

    def test_runtime_failure_stops_before_hardware(self):
        self.peer.fault = "runtime"
        report = self.failure("monitor", "runtime_failed")
        self.assertEqual(report["execution"], "failed")
        self.assertNotIn("read", self.peer.calls)

    def test_stale_log_does_not_receive_new_authorization(self):
        self.play()
        self.peer.fault = "old_log"
        self.failure("monitor", "run_changed")
        self.assertEqual(self.approvals, [self.fixture.operation, "run-1", self.fixture.operation])
        self.assertEqual(self.peer.calls.count("serial_logs"), 2)

    def test_restart_between_pages(self):
        self.peer.fault = "restart"
        self.failure("monitor", "run_changed")
        self.assertEqual(self.peer.calls.count("serial_logs"), 2)
        self.assertNotIn("read", self.peer.calls)

    def test_stale_hardware_after_replay(self):
        self.play()
        self.peer.fault = "old_sample"
        self.failure("hardware.imu", "run_changed")
        self.assertEqual(self.peer.calls.count("read"), 5)

    def test_old_reference_is_rejected_before_read(self):
        self.session.select("fixture")
        state = HardwareState()
        state.begin("previous", self.fixture.language, INITIAL.pins)
        with self.assertRaises(HardwareError) as caught:
            compare_hardware(self.session, state.snapshot(True, True), run_id="current")
        self.assertEqual((caught.exception.channel, caught.exception.reason),
                         ("reference", "run_changed"))
        self.assertFalse(self.peer.calls)

    def test_missing_revision(self):
        self.peer.fault = "no_revision"
        self.failure("hardware", "missing_revision")

    def test_mixed_hardware_revisions(self):
        self.peer.fault = "mixed"
        self.failure("hardware.imu", "state_changed")
        self.assertEqual(self.peer.calls.count("read"), 2)

    def test_hardware_disconnect_discards_partial_result(self):
        self.peer.fault = "unplug"
        result = self.failure("hardware.imu", "disconnected")
        self.assertEqual(result["execution"], "completed")
        self.assertEqual(self.peer.calls.count("read"), 2)
        self.assertNotIn("differences", result)

    def test_replacement_with_same_serial_during_monitor(self):
        replacement = ReplayPeer(self.fixture)

        def swap(stream):
            self.peers[1] = replacement
            return True

        report = replay(self.session, self.peer, approve_deploy=lambda plan: True, approve_logs=swap)
        self.assertEqual((report["stage"], report["reason"]), ("monitor", "disconnected"))
        self.assertNotIn("serial_logs", self.peer.calls)
        self.assertFalse(replacement.calls)
        self.assertFalse(self.other.calls)

    def test_difference_is_not_a_transport_failure(self):
        self.peer.fault = "mismatch"
        result = self.failure("compare", "mismatch")
        difference, = result["differences"]
        self.assertEqual((difference.field, difference.expected, difference.actual),
                         ("touch.x", 640, 641))


class MicroPythonCases(ReplayCases):
    fixture = Fixture("py", UPLOAD, "main.py", (EXAMPLE / "main.py").read_bytes())


def build_arduino(compiler, folder):
    exe = Path(folder) / "UsbReplay.exe"
    subprocess.run(
        [compiler, "-x", "c++", "-std=c++17", "-Os", "-DTAB5_USB_REPLAY",
         "-I", str(ROOT / "source"), str(EXAMPLE / "UsbReplay.ino"), "-o", str(exe)],
        cwd=folder, check=True, timeout=60,
    )
    return Fixture("cpp", FLASH, "firmware.bin", exe.read_bytes(), exe)


class ArduinoBuild:
    @classmethod
    def setUpClass(cls):
        compiler = shutil.which(os.getenv("CXX", "g++")) or shutil.which("clang++")
        if not compiler:
            raise unittest.SkipTest("C++17 compiler unavailable")
        build = tempfile.TemporaryDirectory()
        cls.addClassCleanup(build.cleanup)
        cls.fixture = build_arduino(compiler, build.name)


class ArduinoCases(ArduinoBuild, ReplayCases):
    def test_partial_flash_does_not_replace_previous_image(self):
        self.peer.files["firmware.bin"] = b"previous"
        self.peer.fault = "partial_flash"
        report = self.failure("deployment.transfer", "disconnected")
        self.assertEqual(report["execution"], "pending")
        self.assertEqual(self.peer.calls.count("chunk"), 2)
        self.assertGreater(len(self.peer.buffer), 0)
        self.assertLess(len(self.peer.buffer), len(self.fixture.payload))
        self.assertEqual(self.peer.files, {"firmware.bin": b"previous"})
        self.assertNotIn("finish", self.peer.calls)
        self.assertEqual(self.peer.generation, 0)

    def test_micropython_log_is_not_authorized_for_arduino(self):
        self.peer.fault = "wrong_language"
        self.failure("monitor", "run_changed")
        self.assertEqual(self.approvals, [FLASH])
        self.assertNotIn("serial_logs", self.peer.calls)
        self.assertNotIn("read", self.peer.calls)

    def test_corrupt_image_is_not_started(self):
        self.peer.fail = "chunk", "corrupt"
        self.failure("deployment.verify", "verify_failed")
        self.assertGreater(self.peer.calls.count("chunk"), 1)
        self.assertFalse(self.peer.files)
        self.assertEqual(self.peer.generation, 0)
        self.assertNotIn("serial_status", self.peer.calls)

    def test_upload_capability_cannot_authorize_flash(self):
        self.peer.features.remove(FLASH)
        self.peer.features.append(UPLOAD)
        self.failure("deployment.identify", "unsupported")
        self.assertFalse(self.approvals)
        self.assertNotIn("begin", self.peer.calls)
