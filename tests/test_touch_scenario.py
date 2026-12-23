"""Replay the repository's touch scenario in disposable Docker sessions."""

import json
import os
import subprocess
import time
import unittest
from io import BytesIO
from pathlib import Path

from adapters.cli.__main__ import wait_for_display
from emulator.sandbox.lab import Lab


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "TouchDisplayTest"
SKETCHES = {"cpp": "TouchDisplayTest.ino", "py": "main.py"}


def scenario():
    return json.loads((EXAMPLE / "scenario.json").read_text(encoding="utf-8"))


def container_exists(backend, name):
    # Include stopped containers, and ignore concurrent sessions.
    result = subprocess.run(
        [*backend.cli, "ps", "-aq", "--filter", f"name=^/{name}$"],
        env=backend.env,
        capture_output=True,
        check=True,
        timeout=10,
    )
    return bool(result.stdout.strip())


@unittest.skipUnless(os.getenv("TAB5_TEST_SANDBOX") == "1", "Requires Linux Docker")
class TouchScenarioTests(unittest.TestCase):
    def check_frame(self, lab, run, cursor, timeout, previous_id, button, rgb, stage):
        from PIL import Image

        try:
            wait_for_display(lab, run, cursor, timeout)
            metadata, png = lab.capture_screen(run)
        except (RuntimeError, ValueError) as error:
            self.fail(f"{stage}: {error}")
        self.assertEqual(metadata["run_id"], run, stage)
        self.assertGreater(metadata["frame_id"], previous_id, stage)
        with Image.open(BytesIO(png)) as image:
            self.assertEqual((image.format, image.size, image.mode), ("PNG", (1280, 720), "RGB"))
            actual = image.crop(button).getextrema()
            expected = tuple((channel, channel) for channel in rgb)
            self.assertEqual(actual, expected, f"{stage}: unexpected button RGB at {button}")
            return metadata["frame_id"], image.copy()

    def replay(self, language, case):
        from PIL import ImageChops

        code = (EXAMPLE / SKETCHES[language]).read_text(encoding="utf-8")
        button = tuple(case["button"])
        with Lab() as lab:
            revision = lab.set_code(language, code, 0)["code_revision"]
            cursor = lab.snapshot()["cursor"]
            started = lab.start("run", revision)
            self.assertEqual(started["status"], "running", started)
            run = started["run_id"]
            with lab.lock:
                self.assertIsNotNone(lab.job, lab.last)
                name = lab.job.name
            try:
                self.assertTrue(container_exists(lab.backend, name), "Missing live container")
                frame_id, previous = self.check_frame(
                    lab, run, cursor, case["timeout_ms"], 0, button,
                    case["initial_rgb"], f"{language} initial",
                )
                for index, step in enumerate(case["steps"], start=1):
                    stage = f"{language} step {index} tap {step['tap']}"
                    if index > 1:
                        # Both sketches sample release in a 10 ms polling loop.
                        time.sleep(0.1)
                    pressed = lab.tap(*step["tap"], duration_ms=step["duration_ms"])
                    self.assertEqual(pressed["run_id"], run, stage)
                    self.assertFalse(lab.snapshot()["touch"]["pressed"], stage)
                    frame_id, current = self.check_frame(
                        lab, run, pressed["cursor"], case["timeout_ms"], frame_id,
                        button, step["expected_rgb"], stage,
                    )
                    changed = ImageChops.difference(previous, current).getbbox()
                    self.assertEqual(changed, button, f"{stage}: unexpected change bounds")
                    previous = current
            finally:
                if lab.snapshot()["status"]["run_id"] == run:
                    lab.stop(run)
                self.assertFalse(container_exists(lab.backend, name), f"Leaked container {name}")

    def test_replay_twice(self):
        case = scenario()
        for language in SKETCHES:
            for attempt in (1, 2):
                with self.subTest(language=language, attempt=attempt):
                    self.replay(language, case)

    def test_missed_tap_reports_timeout(self):
        case = scenario()
        case["steps"][0]["tap"] = [0, 0]
        case["timeout_ms"] = 1500
        for language in SKETCHES:
            with self.subTest(language=language):
                with self.assertRaisesRegex(
                    AssertionError, f"{language} step 1 .*Timed out waiting for a display update"
                ):
                    self.replay(language, case)

    def test_wrong_color_reports_step(self):
        case = scenario()
        case["steps"][1]["expected_rgb"] = [0, 0, 255]
        for language in SKETCHES:
            with self.subTest(language=language):
                with self.assertRaisesRegex(
                    AssertionError, f"{language} step 2 .*unexpected button RGB"
                ):
                    self.replay(language, case)
