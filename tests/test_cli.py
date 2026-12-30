"""Standalone CLI tests with opt-in Linux Docker coverage."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOUCH = ROOT / "examples" / "TouchDisplayTest"


def cli(*args, env=None):
    return subprocess.run(
        [sys.executable, "-B", "-m", "adapters.cli", *args],
        cwd=ROOT,
        # Match the pipe decoder even when Windows defaults to a legacy code page.
        env=dict(os.environ if env is None else env, PYTHONIOENCODING="utf-8"),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=75,
    )


class CLIArgumentsTests(unittest.TestCase):
    def test_rejects_out_of_bounds_tap_before_starting_docker(self):
        result = cli(
            TOUCH / "main.py", "--png", "unused.png", "--tap", "1280", "0",
            env=dict(os.environ, PATH="", PYTHONIOENCODING="cp1252"),
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("Tap coordinates must be within 1280 × 720", result.stderr)
        self.assertEqual(result.stdout, "")


@unittest.skipUnless(os.getenv("TAB5_TEST_SANDBOX") == "1", "Requires Linux Docker")
class CLISandboxTests(unittest.TestCase):
    def test_dual_language_touch_captures(self):
        from PIL import Image, ImageChops

        button = (480, 280, 800, 440)
        images = {}
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            for language, file in (("cpp", "TouchDisplayTest.ino"), ("py", "main.py")):
                with self.subTest(language=language):
                    before = folder / f"{language}-before.png"
                    after = folder / f"{language}-after.png"
                    result = cli(
                        TOUCH / file, "--tap", "640", "360",
                        "--before-png", before, "--png", after,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    summary = json.loads(result.stdout)
                    self.assertEqual(summary["language"], language)
                    initial, updated = summary["captures"]
                    self.assertEqual(initial["run_id"], updated["run_id"])
                    self.assertLess(initial["frame_id"], updated["frame_id"])
                    frames = []
                    for capture, path in zip((initial, updated), (before, after)):
                        self.assertEqual(capture["path"], str(path))
                        self.assertEqual(capture["orientation"], "landscape")
                        self.assertEqual((capture["width"], capture["height"]), (1280, 720))
                        with Image.open(path) as png:
                            self.assertEqual((png.format, png.mode, png.size), ("PNG", "RGB", (1280, 720)))
                            frames.append(png.copy())
                    first, second = frames
                    self.assertEqual(first.crop(button).getextrema(), ((255, 255), (0, 0), (0, 0)))
                    self.assertEqual(second.crop(button).getextrema(), ((0, 0), (255, 255), (0, 0)))
                    self.assertEqual(ImageChops.difference(first, second).getbbox(), button)
                    images[language] = [frame.tobytes() for frame in frames]
        self.assertEqual(images["cpp"], images["py"])

    def test_capture_without_tap(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "screen.png"
            result = cli(TOUCH / "main.py", "--png", target)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(len(json.loads(result.stdout)["captures"]), 1)
            self.assertTrue(target.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))

    def test_no_frame_after_tap_leaves_outputs_untouched(self):
        with tempfile.TemporaryDirectory() as temporary:
            before = Path(temporary) / "before.png"
            after = Path(temporary) / "after.png"
            after.write_bytes(b"previous contents")
            result = cli(
                TOUCH / "main.py", "--tap", "0", "0", "--wait-ms", "900",
                "--before-png", before, "--png", after,
            )
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn("Timed out waiting for a display update", result.stderr)
            self.assertEqual(result.stdout, "")
            self.assertFalse(before.exists())
            self.assertEqual(after.read_bytes(), b"previous contents")
