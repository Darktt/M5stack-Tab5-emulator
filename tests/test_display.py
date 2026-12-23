"""Optional headless display tests, including the real language shims."""

import importlib.util
import unittest
from io import BytesIO
from pathlib import Path

from emulator.core.state import DEFAULT_INPUT
from emulator.hardware.display import FrameBuffer
from emulator.runtime.manager import RuntimeManager, compiler

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "examples" / "DisplayTestPattern"


@unittest.skipUnless(importlib.util.find_spec("PIL"), "optional Pillow required")
class DisplayTests(unittest.TestCase):
    def test_fixed_patterns(self):
        with RuntimeManager(ROOT, mode="temporary") as runtime:
            images = {}
            for language, name in (("cpp", "DisplayTestPattern.ino"), ("py", "main.py")):
                with self.subTest(language=language):
                    if language == "cpp" and not compiler:
                        self.skipTest("C++ compiler unavailable")

                    frame = FrameBuffer(language)
                    self.assertEqual(frame.image.getpixel((0, 0)), (0, 0, 0))
                    cursor = runtime.snapshot()["cursor"]
                    runtime.run(
                        language,
                        (FIXTURES / name).read_text(encoding="utf-8"),
                        DEFAULT_INPUT,
                        frame.feed,
                    )
                    stopped = runtime.events.read(cursor, runtime.snapshot)["events"][-1]
                    self.assertEqual(stopped["data"]["reason"], "completed")

                    from PIL import Image

                    with Image.open(BytesIO(frame.png())) as png:
                        self.assertEqual((png.mode, png.size), ("RGB", (1280, 720)))
                        cases = {
                            (0, 0): (33, 32, 33),
                            (32, 40): (255, 0, 0),
                            (192, 40): (33, 32, 33),
                            (208, 40): (0, 255, 0),
                            (384, 40): (0, 0, 255),
                            (520, 128): (255, 255, 255),
                            (0, 200): (255, 255, 0),
                            (48, 200): (33, 32, 33),
                            (1279, 719): (0, 255, 255),
                            (0, 320): (255, 0, 255),
                            (24, 320): (33, 32, 33),
                        }
                        for point, color in cases.items():
                            self.assertEqual(png.getpixel(point), color, point)
                        text_area = png.crop((32, 400, 220, 420))
                        self.assertEqual(
                            text_area.getextrema(), ((33, 255), (32, 255), (33, 255))
                        )
                        images[language] = png.tobytes()
            if len(images) == 2:
                self.assertEqual(images["cpp"], images["py"])

    def test_ignore_non_drawing_and_malformed_commands(self):
        frame = FrameBuffer("cpp")
        for line in (
            b"@ready\n",
            b"@p 54 1\n",
            b"@r 10 10 20 20\n",
            b"@r 10 10 NaN 20 65535\n",
            b"@b 65536\n",
            b"@t 4 5\n",
        ):
            self.assertFalse(frame.feed(line), line)
        self.assertTrue(frame.feed(b"@t 0 2147483647 offscreen"))
        self.assertTrue(frame.feed(b"@t -2147483648 0 offscreen"))
        self.assertIsNone(frame.image.getbbox())
        self.assertTrue(frame.feed(b"@b 65535\r\n"))
        self.assertEqual(frame.image.getpixel((1279, 719)), (255, 255, 255))
