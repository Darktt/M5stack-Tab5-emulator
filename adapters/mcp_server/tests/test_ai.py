"""Opt-in tests against real isolated containers. No access to the editor."""

import os
import subprocess
import sys
import unittest
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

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


class SafeDefaults(unittest.TestCase):
    def test_no_engine(self):
        for args in (["--ai"], ["--ai", "--attach", "invalid"]):
            p = subprocess.run(
                [sys.executable, "-B", str(ROOT / "tab5_mcp.py"), *args],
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
    async def test_ai_session(self):
        params = StdioServerParameters(
            command=sys.executable,
            args=["-B", str(ROOT / "tab5_mcp.py"), "--ai"],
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
        from unittest.mock import patch

        from emulator.core.state import DEFAULT_INPUT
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
        weakened = tuple(arg for arg in docker.POLICY if arg != "--read-only")
        with patch.object(docker, "POLICY", weakened):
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
