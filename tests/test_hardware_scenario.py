"""Replay GPIO and six-axis IMU inputs through the real Linux sandbox."""

import json
import os
import unittest
from pathlib import Path

from emulator.sandbox.lab import Lab
from tests.sandbox_scenario import running_sketch


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "HardwareScenario"
SKETCHES = {"cpp": "HardwareScenario.ino", "py": "main.py"}


def scenario():
    return json.loads((EXAMPLE / "scenario.json").read_text(encoding="utf-8"))


def apply_input(lab, step):
    if "gpio" in step:
        (pin, value), = step["gpio"].items()
        return lab.gpio(int(pin), value)
    if "accel_g" in step:
        return lab.imu(False, *step["accel_g"])
    return lab.imu(True, *step["gyro_dps"])


@unittest.skipUnless(os.getenv("TAB5_TEST_SANDBOX") == "1", "Requires Linux Docker")
class HardwareScenarioTests(unittest.TestCase):
    def check_inputs(self, snapshot, inputs, stage):
        self.assertEqual(snapshot["gpio"]["inputs"], inputs["gpio"], stage)
        for axis in ("accel_g", "gyro_dps"):
            self.assertEqual(snapshot["imu"][axis], inputs[axis], stage)

    def wait_outputs(self, lab, run, cursor, changes, timeout, stage):
        # Start every wait at the action cursor, even if output arrived before polling.
        for pin, level in changes.items():
            result = lab.wait_gpio(run, int(pin), level, cursor, timeout)
            if not result["matched"]:
                actual = lab.snapshot()["gpio"]["outputs"].get(pin)
                self.fail(
                    f"{stage}: G{pin} expected {level}, got {actual}, "
                    f"reason={result['reason']}"
                )
            self.assertEqual(result["run_id"], run, stage)
            self.assertGreater(result["cursor"], cursor, stage)

    def replay(self, language, case):
        code = (EXAMPLE / SKETCHES[language]).read_text(encoding="utf-8")
        initial = case["initial"]
        inputs = {key: initial[key] for key in ("gpio", "accel_g", "gyro_dps")}
        outputs = initial["outputs"].copy()
        timeout = case["timeout_ms"]
        with Lab() as lab:
            for pin, value in inputs["gpio"].items():
                lab.gpio(int(pin), value, "input")
            for pin in outputs:
                lab.gpio(int(pin), 0, "output")
            lab.imu(False, *inputs["accel_g"])
            lab.imu(True, *inputs["gyro_dps"])
            with running_sketch(self, lab, language, code) as (run, cursor):
                stage = f"{language} initial"
                self.check_inputs(lab.snapshot(), inputs, stage)
                self.wait_outputs(lab, run, cursor, outputs, timeout, stage)
                self.assertEqual(lab.snapshot()["gpio"]["outputs"], outputs, stage)

                for index, step in enumerate(case["steps"], 1):
                    stage = f"{language} step {index}"
                    previous = lab.snapshot()
                    try:
                        action = apply_input(lab, step)
                    except ValueError as error:
                        self.check_inputs(lab.snapshot(), inputs, stage)
                        self.assertEqual(
                            lab.snapshot()["input_revision"], previous["input_revision"]
                        )
                        self.fail(f"{stage}: rejected input {step}: {error}")
                    self.assertEqual(action["run_id"], run, stage)
                    self.assertGreater(action["cursor"], previous["cursor"], stage)
                    self.assertGreater(
                        action["input_revision"], previous["input_revision"], stage
                    )
                    for key in inputs:
                        if key in step:
                            inputs[key] = step[key]
                    self.check_inputs(lab.snapshot(), inputs, stage)
                    self.wait_outputs(
                        lab, run, action["cursor"], step["expect"],
                        step.get("timeout_ms", timeout), stage,
                    )
                    outputs.update(step["expect"])
                    self.assertEqual(lab.snapshot()["gpio"]["outputs"], outputs, stage)

    def test_replay_twice(self):
        case = scenario()
        for language in SKETCHES:
            for attempt in (1, 2):
                with self.subTest(language=language, attempt=attempt):
                    self.replay(language, case)

    def test_stale_levels_cannot_satisfy_wait(self):
        for language in SKETCHES:
            for index, pin in ((1, "54"), (3, "46"), (9, "49")):
                with self.subTest(language=language, step=index):
                    case = scenario()
                    step = case["steps"][index - 1]
                    step["expect"][pin] = 0  # Already LOW before the input changed.
                    step["timeout_ms"] = 800
                    with self.assertRaisesRegex(
                        AssertionError,
                        f"{language} step {index}: G{pin} expected 0, got 1, reason=timeout",
                    ):
                        self.replay(language, case)

    def test_invalid_inputs_leave_state_unchanged(self):
        for language in SKETCHES:
            for key, value, reason in (
                ("gpio", {"53": 2}, "Invalid pin or level"),
                ("gpio", {"54": 1}, "Configure this pin as input first"),
                ("accel_g", [2.1, 0, 1], "Acceleration"),
                ("gyro_dps", [0, 0, -361], "Acceleration"),
            ):
                with self.subTest(language=language, key=key, value=value):
                    case = scenario()
                    case["steps"] = [{key: value, "expect": {}}]
                    with self.assertRaisesRegex(
                        AssertionError, f"{language} step 1: rejected input .*: {reason}"
                    ):
                        self.replay(language, case)
