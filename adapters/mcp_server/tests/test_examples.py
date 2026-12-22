"""Run the bundled examples through the manual test runtime, never via an MCP tool."""

import re
import unittest
from pathlib import Path

from emulator.runtime.limits import Limits
from emulator.runtime.manager import RuntimeManager

ROOT = Path(__file__).resolve().parents[3]
DOCS = ROOT / "adapters" / "mcp_server" / "docs"


class ExampleTests(unittest.TestCase):
    def test_documented_sketches(self):
        for doc, language in (("arduino", "cpp"), ("micropython", "py")):
            with (
                self.subTest(api=doc),
                RuntimeManager(
                    ROOT, mode="temporary", limits=Limits(run_seconds=5)
                ) as runtime,
            ):
                text = (DOCS / (doc + ".md")).read_text(encoding="utf-8")
                code = re.search(r"```(?:cpp|python)\n(.*?)\n```", text, re.DOTALL)[1]
                pins = [-1] * 55
                pins[53] = 0
                state = " ".join(map(str, [1, 120, 80, 0, 0, 1, 0, 0, 0, *pins]))
                output = []

                def receive(line, output=output, runtime=runtime):
                    output.append(line)
                    if line.startswith(b"@c "):
                        runtime.stop()

                runtime.run(language, code, state, receive)
                self.assertIn(b"@p 54 1\n", output[:10])
                color = 65535 if language == "cpp" else 16777215
                self.assertIn(f"@c 120 80 12 {color}\n".encode(), output[:10])
