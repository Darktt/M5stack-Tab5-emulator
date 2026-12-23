"""AI tool tests with simulated transport and opt-in Linux Docker coverage."""

import asyncio
import base64
import json
import os
import subprocess
import sys
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.server.fastmcp import FastMCP
from mcp.shared.memory import create_connected_server_and_client_session
from PIL import Image, ImageChops

from adapters.mcp_server.__main__ import serve
from emulator.core.state import DEFAULT_INPUT
from emulator.runtime.manager import RuntimeManager, compiler
from emulator.sandbox.lab import Lab

ROOT = Path(__file__).resolve().parents[3]
CPP = """#include <M5Unified.h>
void setup(){M5.begin();pinMode(53,INPUT);pinMode(54,OUTPUT);}
void loop(){
 M5.update();float x,y,z,gx,gy,gz;
 M5.Imu.getAccel(&x,&y,&z);M5.Imu.getGyro(&gx,&gy,&gz);
 digitalWrite(54,digitalRead(53)||M5.Touch.getCount()||x>0.5||gz>20);
 delay(20);
}
"""
PYTHON = """import time, M5
from machine import Pin
a=Pin(53,Pin.IN)
b=Pin(54,Pin.OUT)
while True:
 M5.update()
 b.value(a.value() or M5.Touch.getCount() or M5.Imu.getAccel()[0]>0.5 or M5.Imu.getGyro()[2]>20)
 time.sleep_ms(20)
"""


PATTERNS = ROOT / "examples" / "DisplayTestPattern"
SKETCHES = [
    ("cpp", (PATTERNS / "DisplayTestPattern.ino").read_text(encoding="utf-8")),
    ("py", (PATTERNS / "main.py").read_text(encoding="utf-8")),
    ("py", "pass"),
]


async def check_screens(test, client):
    async def call(name, **arguments):
        result = await client.call_tool("tab5_" + name, arguments)
        test.assertFalse(result.isError, result.content)
        return result.structuredContent

    async def finish(run_id):
        for _ in range(400):
            result = (await call("get_status"))["last_result"]
            if result and result["run_id"] == run_id:
                test.assertEqual(result["status"], "completed", result)
                return
            await asyncio.sleep(0.025)
        test.fail(f"Run {run_id} did not complete")

    capabilities = (await call("get_capabilities"))["capabilities"]
    test.assertTrue(capabilities["screenshot"])
    status = await call("get_status")
    session_id = status["session_id"]
    revision = 0
    previous = None
    images = []
    for language, source in SKETCHES:
        revision = (await call(
            "set_code", language=language, code=source, base_revision=revision
        ))["code_revision"]
        # Reuse the same code revision for a second run, without an intervening edit.
        runs = 1 if source == "pass" else 2
        for _ in range(runs):
            cursor = (await call("get_status"))["cursor"]
            run_id = (await call("run", code_revision=revision))["run_id"]
            if previous is not None:
                result = await client.call_tool("tab5_capture_screen", {"run_id": previous})
                test.assertTrue(result.isError)
            previous = run_id
            await finish(run_id)
            result = await client.call_tool("tab5_capture_screen", {"run_id": run_id})
            display = (await call("get_display_info"))["display"]
            test.assertEqual(display["run_id"], run_id)
            events = (await call("get_events", session_id=session_id, after=cursor))["events"]
            updates = [event for event in events if event["type"] == "display.updated"]
            if source == "pass":
                test.assertTrue(result.isError)
                test.assertIsNone(display["frame_id"])
                test.assertEqual(updates, [])
                continue

            test.assertFalse(result.isError, result.content)
            test.assertEqual(result.structuredContent, display)
            test.assertEqual(display["orientation"], "landscape")
            test.assertGreaterEqual(display["frame_id"], 1)
            test.assertEqual(updates[-1]["run_id"], run_id)
            test.assertEqual(updates[-1]["data"], {"frame_id": display["frame_id"]})
            image, = [block for block in result.content if block.type == "image"]
            test.assertEqual(image.mimeType, "image/png")
            with Image.open(BytesIO(base64.b64decode(image.data, validate=True))) as png:
                test.assertEqual(png.format, "PNG")
                test.assertEqual((png.size, png.mode), ((1280, 720), "RGB"))
                test.assertEqual(png.size, (display["width"], display["height"]))
                test.assertEqual(png.getpixel((0, 0)), (33, 32, 33))
                test.assertEqual(png.getpixel((32, 40)), (255, 0, 0))
                test.assertEqual(png.getpixel((1279, 719)), (0, 255, 255))
                images.append(png.tobytes())
    test.assertTrue(all(image == images[0] for image in images[1:]))


async def check_touch_display(test, client):
    async def call(name, **arguments):
        result = await client.call_tool("tab5_" + name, arguments)
        test.assertFalse(result.isError, result.content)
        return result.structuredContent

    async def wait_frame(after, run_id):
        deadline = asyncio.get_running_loop().time() + 8
        while asyncio.get_running_loop().time() < deadline:
            result = await call("get_events", session_id=session_id, after=after)
            test.assertFalse(result["reset"])
            for event in result["events"]:
                if event["type"] == "display.updated" and event["run_id"] == run_id:
                    return event["data"]["frame_id"]
            after = result["cursor"]
            await asyncio.sleep(0.025)
        test.fail(f"No display.updated for run {run_id}")

    async def capture(run_id, frame_id):
        result = await client.call_tool("tab5_capture_screen", {"run_id": run_id})
        test.assertFalse(result.isError, result.content)
        test.assertEqual(result.structuredContent["run_id"], run_id)
        test.assertEqual(result.structuredContent["frame_id"], frame_id)
        image, = [block for block in result.content if block.type == "image"]
        test.assertEqual(image.mimeType, "image/png")
        with Image.open(BytesIO(base64.b64decode(image.data, validate=True))) as png:
            test.assertEqual(png.format, "PNG")
            test.assertEqual((png.size, png.mode), ((1280, 720), "RGB"))
            return png.copy()

    session_id = (await call("get_status"))["session_id"]
    revision = 0
    captures = {}
    button = (480, 280, 800, 440)
    files = ROOT / "examples" / "TouchDisplayTest"
    for language, name in (("cpp", "TouchDisplayTest.ino"), ("py", "main.py")):
        with test.subTest(language=language):
            revision = (await call(
                "set_code", language=language, code=(files / name).read_text(encoding="utf-8"),
                base_revision=revision,
            ))["code_revision"]
            cursor = (await call("get_status"))["cursor"]
            run_id = (await call("run", code_revision=revision))["run_id"]
            try:
                first_id = await wait_frame(cursor, run_id)
                before = await capture(run_id, first_id)
                pressed = await call("tap", x=640, y=360, duration_ms=150)
                test.assertEqual(pressed["run_id"], run_id)
                second_id = await wait_frame(pressed["cursor"], run_id)
                test.assertGreater(second_id, first_id)
                after = await capture(run_id, second_id)

                test.assertEqual(before.crop(button).getextrema(), ((255, 255), (0, 0), (0, 0)))
                test.assertEqual(after.crop(button).getextrema(), ((0, 0), (255, 255), (0, 0)))
                test.assertEqual(ImageChops.difference(before, after).getbbox(), button)
                captures[language] = before, after
            finally:
                await call("stop", run_id=run_id)
    return captures


class DisplayProtocolTests(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(compiler, "Requires a local compiler")
    async def test_display_through_mcp_with_simulated_container_transport(self):
        # Run the repository's trusted fixtures locally. Substitute only the
        # container transport, then exercise Job, Lab and the real MCP result type.
        transcripts = []
        with RuntimeManager(ROOT, mode="temporary") as runtime:
            for language, source in SKETCHES:
                lines = []
                runtime.run(language, source, DEFAULT_INPUT, lines.append)
                records = [
                    {"type": "display", "record": base64.b64encode(line.strip(b"\r\n")).decode()}
                    for line in lines
                    if line.startswith((b"@b ", b"@r ", b"@c ", b"@t "))
                ]
                messages = [{"type": "isolated"}, {"type": "started"}, *records, {"type": "done"}]
                transcript = b"".join(json.dumps(msg).encode() + b"\n" for msg in messages)
                transcripts.extend([transcript] * (1 if source == "pass" else 2))

        processes = [
            Mock(stdout=BytesIO(wire), poll=Mock(return_value=0), wait=Mock(return_value=0))
            for wire in transcripts
        ]
        backend = Mock(cli=["docker"], env={}, image="test")
        with (
            patch("emulator.sandbox.lab.Docker", return_value=backend),
            patch("emulator.sandbox.docker.sp.Popen", side_effect=processes),
            Lab() as lab,
        ):
            # Capture the configured framework instance before starting stdio.
            with patch.object(FastMCP, "run", autospec=True) as run_server:
                serve(lab, ai=True)
            server = run_server.call_args.args[0]
            async with create_connected_server_and_client_session(server) as client:
                await check_screens(self, client)


class SafeDefaults(unittest.TestCase):
    def test_no_engine(self):
        for args in (["--ai"], ["--ai", "--attach", "invalid"]):
            p = subprocess.run(
                [sys.executable, "-B", str(ROOT / "source" / "tab5_mcp.py"), *args],
                env=dict(os.environ, PATH=""),
                capture_output=True,
                timeout=20,
                check=False,
            )
            self.assertNotEqual(p.returncode, 0)
            self.assertFalse(p.stdout)


@unittest.skipUnless(
    os.getenv("TAB5_TEST_SANDBOX") == "1", "Requires local Docker and the built image"
)
class SandboxTests(unittest.IsolatedAsyncioTestCase):
    async def test_ai_screenshots(self):
        params = StdioServerParameters(
            command=sys.executable,
            args=["-B", str(ROOT / "source" / "tab5_mcp.py"), "--ai"],
            cwd=str(ROOT),
        )
        async with (
            stdio_client(params) as (reader, writer),
            ClientSession(reader, writer) as client,
        ):
            await client.initialize()
            await check_screens(self, client)

    async def test_ai_touch_updates_display(self):
        params = StdioServerParameters(
            command=sys.executable,
            args=["-B", str(ROOT / "source" / "tab5_mcp.py"), "--ai"],
            cwd=str(ROOT),
        )
        async with (
            stdio_client(params) as (reader, writer),
            ClientSession(reader, writer) as client,
        ):
            await client.initialize()
            captures = await check_touch_display(self, client)
            for cpp, py in zip(captures["cpp"], captures["py"]):
                self.assertEqual(cpp.tobytes(), py.tobytes())

    async def test_ai_session(self):
        params = StdioServerParameters(
            command=sys.executable,
            args=["-B", str(ROOT / "source" / "tab5_mcp.py"), "--ai"],
            cwd=str(ROOT),
        )
        async with (
            stdio_client(params) as (reader, writer),
            ClientSession(reader, writer) as client,
        ):
            await client.initialize()

            async def call(name, **args):
                result = await client.call_tool("tab5_" + name, args)
                self.assertFalse(result.isError, result.content)
                return result.structuredContent

            self.assertTrue((await call("get_capabilities"))["capabilities"]["sandbox"])
            self.assertEqual((await call("get_code"))["code"], "")
            await call("configure_gpio", pin=53, mode="input")
            await call("configure_gpio", pin=54, mode="output")
            self.assertTrue(
                (
                    await client.call_tool("tab5_set_gpio", {"pin": 54, "value": 1})
                ).isError
            )
            for index, (language, source) in enumerate([("py", PYTHON), ("cpp", CPP)]):
                code = await call(
                    "set_code", language=language, code=source, base_revision=index
                )
                revision = code["code_revision"]
                self.assertEqual((await call("get_code"))["code"], source)
                self.assertTrue(
                    (
                        await client.call_tool("tab5_compile", {"code_revision": index})
                    ).isError
                )
                self.assertEqual(
                    (await call("compile", code_revision=revision))["status"],
                    "compiled",
                )
                run = await call("run", code_revision=revision)
                self.assertEqual(run["status"], "running", run)
                rid = run["run_id"]
                self.assertTrue(
                    (await client.call_tool("tab5_stop", {"run_id": rid + 1})).isError
                )
                for name, params, level in [
                    ("set_gpio", {"pin": 53, "value": 1}, 1),
                    ("set_gpio", {"pin": 53, "value": 0}, 0),
                    ("press", {"x": 123, "y": 321}, 1),
                    ("release", {}, 0),
                    ("set_acceleration", {"x": 1, "y": 0, "z": 1}, 1),
                    ("set_acceleration", {"x": 0, "y": 0, "z": 1}, 0),
                    ("set_gyroscope", {"x": 0, "y": 0, "z": 42}, 1),
                    ("set_gyroscope", {"x": 0, "y": 0, "z": 0}, 0),
                ]:
                    changed = await call(name, **params)
                    result = await call(
                        "wait_for_gpio",
                        run_id=rid,
                        pin=54,
                        value=level,
                        after=changed["cursor"],
                        timeout_ms=5000,
                    )
                    self.assertTrue(result["matched"], (language, name, result))
                self.assertEqual((await call("stop", run_id=rid))["status"], "stopped")
            await call("set_code", language="py", code="if :", base_revision=2)
            failure = await call("compile", code_revision=3)
            self.assertEqual(failure["status"], "error")
            self.assertEqual((await call("get_errors"))["error"]["line"], 1)
            # Disconnect during a live run. CI checks for orphaned containers.
            await call("set_code", language="py", code=PYTHON, base_revision=3)
            self.assertEqual((await call("run", code_revision=4))["status"], "running")


@unittest.skipUnless(os.getenv("TAB5_TEST_SANDBOX") == "1", "Requires local Docker")
class IsolationTests(unittest.TestCase):
    def test_real_boundary(self):
        from emulator.sandbox import docker

        engine = docker.Docker()
        self.addCleanup(engine.close)
        request = {
            "action": "run",
            "language": "py",
            "pins": DEFAULT_INPUT,
            "code": """import os
assert os.getenv('TAB5_TEST_SANDBOX') is None
try:
    os.stat('/var/run/docker.sock')
except OSError:
    pass
else:
    raise RuntimeError('unexpected Docker socket')
assert 'previous' not in os.listdir('/work')
try:
    open('/tmp/tab5-test','w')
except OSError:
    pass
else:
    raise RuntimeError('writable root')
open('/work/previous','w').close()
print('raw data must not reach the client')
""",
        }
        # Even a fresh container from the expected image must pass its own checks.
        for unsafe_policy in (
            tuple(arg for arg in docker.POLICY if arg != "--read-only"),
            tuple(
                "--network=bridge" if arg == "--network=none" else arg
                for arg in docker.POLICY
            ),
        ):
            with patch.object(docker, "POLICY", unsafe_policy):
                outcome = docker.Job(engine).execute(request, self.fail)
                self.assertEqual(outcome["phase"], "sandbox")
        for _ in range(2):
            messages = []
            outcome = docker.Job(engine).execute(request, messages.append)
            self.assertEqual(outcome, {"type": "done"})
            self.assertEqual(messages, [{"type": "started"}])
        request["code"] = 'for _ in range(5000): print("x"*1024)'
        self.assertEqual(
            docker.Job(engine).execute(request, lambda _: None)["reason"],
            "output_limit",
        )
