"""Real MCP client and stdio child. Only use synthetic data in disposable servers."""

import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.exceptions import McpError
from pydantic import AnyUrl

from adapters.mcp_server import Session

ROOT = Path(__file__).resolve().parents[3]


@asynccontextmanager
async def connect(*args):
    params = StdioServerParameters(
        command=sys.executable,
        args=["-B", str(ROOT / "source" / "tab5_mcp.py"), *args],
        cwd=str(ROOT / "adapters"),
    )
    async with (
        stdio_client(params) as (reader, writer),
        ClientSession(reader, writer) as client,
    ):
        await client.initialize()
        yield client


class StdioTests(unittest.IsolatedAsyncioTestCase):
    async def test_launch(self):
        async with connect() as client:
            tools = (await client.list_tools()).tools
            self.assertEqual(
                {t.name for t in tools},
                {
                    "tab5_list_devices",
                    "tab5_get_status",
                    "tab5_get_capabilities",
                    "tab5_list_gpio",
                    "tab5_get_pin_map",
                    "tab5_get_display_info",
                    "tab5_get_events",
                },
            )
            for tool in tools:
                self.assertTrue(tool.annotations.readOnlyHint)
                args = {}
                if tool.name == "tab5_get_events":
                    status = (
                        await client.call_tool("tab5_get_status", {})
                    ).structuredContent
                    args = {
                        "session_id": status["session_id"],
                        "after": status["cursor"],
                    }
                result = await client.call_tool(tool.name, args)
                self.assertFalse(result.isError)
                self.assertIsInstance(result.structuredContent, dict)
            caps = (
                await client.call_tool("tab5_get_capabilities", {})
            ).structuredContent["capabilities"]
            self.assertFalse(caps["execute"] or caps["edit"] or caps["screenshot"])
            self.assertTrue((await client.call_tool("tab5_run", {})).isError)
            resources = (await client.list_resources()).resources
            self.assertEqual(len(resources), 11)
            for resource in resources:
                result = await client.read_resource(resource.uri)
                content = result.contents[0]
                if str(resource.uri).startswith("tab5://docs/"):
                    self.assertEqual(content.mimeType, "text/markdown")
                    self.assertTrue(content.text.startswith("# "))
                else:
                    self.assertIn("session_id", json.loads(content.text))

    async def test_catalog(self):
        async with connect() as client:
            for name, reference in (
                ("arduino", "M5.Touch.getDetail"),
                ("micropython", "M5.Touch.getCount"),
                ("limitations", "RGB565"),
            ):
                result = await client.read_resource(AnyUrl("tab5://docs/" + name))
                self.assertEqual(result.contents[0].mimeType, "text/markdown")
                self.assertIn(reference, result.contents[0].text)
            result = await client.read_resource(AnyUrl("tab5://hardware/pinmap"))
            board = json.loads(result.contents[0].text)["pinmap"]
            self.assertEqual(len(board["pins"]), 55)
            self.assertEqual(len(board["connectors"]), 5)
            full = await client.call_tool("tab5_get_pin_map", {})
            self.assertEqual(full.structuredContent["pinmap"], board)
            filtered = await client.call_tool(
                "tab5_get_pin_map", {"connector": "port.a"}
            )
            port = filtered.structuredContent["pinmap"]
            self.assertEqual(port["connectors"][0]["cells"], [54, 53, "EXT5V", "GND"])
            self.assertEqual([p["gpio"] for p in port["pins"]], [53, 54])
            single = await client.call_tool("tab5_get_pin_map", {"pin": 31})
            self.assertEqual(
                single.structuredContent["pinmap"]["pins"][0]["status"], "shared"
            )

    async def test_catalog_boundaries(self):
        async with connect() as client:
            for args in (
                {"pin": -1},
                {"pin": 55},
                {"connector": "unknown"},
                {"pin": 31, "connector": "PORT.A"},
            ):
                self.assertTrue(
                    (await client.call_tool("tab5_get_pin_map", args)).isError
                )
            with self.assertRaises(McpError):
                await client.read_resource(AnyUrl("tab5://docs/private"))

    def make_server(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        shutil.copytree(
            ROOT / "emulator",
            root / "emulator",
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        shutil.copytree(
            ROOT / "source", root / "source",
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        (root / ".tab5-drafts.json").write_text('{"code":"fake-private-draft"}')
        server = subprocess.Popen(
            [sys.executable, "-B", "source/server.py", "--mcp-readonly"],
            cwd=root,
            env=dict(
                os.environ, TEST_ONLY="1", PYTHONUTF8="1", MICROPYTHON="__use_cpython__"
            ),
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        self.addCleanup(server.stdout.close)
        self.addCleanup(server.wait, timeout=10)
        self.addCleanup(server.terminate)
        url = next(
            line.strip()
            for line in server.stdout
            if line.startswith("http://127.0.0.1:")
        )
        path = root / ".tab5-mcp.json"
        session = Session.attach(path)
        self.addCleanup(session.close)
        http = build_opener(ProxyHandler({}))
        with http.open(url, timeout=3) as page:
            html = page.read().decode()
        key = re.search(r"const key='([a-f0-9]{64})'", html)[1]
        read_key = session.headers["X-Tab5-Read"]
        self.assertNotIn(read_key, html)

        def post(route, body="", token=key):
            headers = {"Origin": url, "X-Key": token}
            if route == "/pins":
                headers["X-Input-Revision"] = str(session.snapshot()["input_revision"])
            return http.open(
                Request(url + route, body.encode(), headers=headers),
                timeout=5,
            )

        with self.assertRaises(HTTPError) as denied:
            post("/stop", token=read_key)
        self.assertEqual(denied.exception.code, 403)
        denied.exception.close()
        return path, session, post, key, read_key

    async def test_attach(self):
        path, session, post, key, read_key = await asyncio.to_thread(self.make_server)
        async with connect("--attach", str(path)) as client:
            code = """from machine import Pin
import time
print('fake-secret-log')
while True:
    Pin(54,Pin.OUT).value(Pin(53,Pin.IN).value())
    time.sleep_ms(25)
"""
            cursor = session.snapshot()["cursor"]
            with post("/py", code) as run:
                try:
                    self.assertEqual(run.readline().strip(), b"@ready")
                    pins = [-1] * 55
                    pins[53] = 1
                    data = " ".join(
                        map(str, [1, 325, 190, 0.5, -0.25, 1, 10, 20, -30, *pins])
                    )
                    with post("/pins", data):
                        pass
                    for _ in range(50):
                        status = (
                            await client.call_tool("tab5_get_status", {})
                        ).structuredContent
                        if status["gpio"]["outputs"].get("54") == 1:
                            break
                        await asyncio.sleep(0.03)
                    capture = await client.call_tool(
                        "tab5_capture_screen", {"run_id": status["status"]["run_id"]}
                    )
                    self.assertTrue(capture.isError)
                    self.assertEqual(status["session_id"], session.session_id)
                    self.assertEqual(
                        status["gpio"], {"inputs": {"53": 1}, "outputs": {"54": 1}}
                    )
                    self.assertEqual(
                        status["touch"], {"pressed": True, "x": 325, "y": 190}
                    )
                    imu = await client.read_resource(AnyUrl("tab5://hardware/imu"))
                    self.assertEqual(
                        json.loads(imu.contents[0].text)["imu"]["gyro_dps"],
                        [10, 20, -30],
                    )
                    args = {"session_id": session.session_id, "after": cursor}
                    events = (
                        await client.call_tool("tab5_get_events", args)
                    ).structuredContent
                    self.assertFalse(events["reset"])
                    self.assertTrue(
                        {
                            "runtime.started",
                            "gpio.changed",
                            "imu.changed",
                            "touch.changed",
                        }
                        <= {e["type"] for e in events["events"]}
                    )
                    self.assertTrue(
                        (
                            await client.call_tool(
                                "tab5_get_events", {**args, "session_id": "other"}
                            )
                        ).isError
                    )
                    for value in (
                        key,
                        read_key,
                        "fake-private-draft",
                        "fake-secret-log",
                        "import time",
                    ):
                        self.assertNotIn(value, json.dumps(events))
                finally:
                    post("/stop").close()
            self.assertEqual(session.snapshot()["status"]["state"], "idle")
        # A new stdio process can resume the same authorized simulator.
        async with connect("--attach", str(path)) as client:
            resumed = (
                await client.call_tool(
                    "tab5_get_events", {**args, "after": events["cursor"]}
                )
            ).structuredContent
            self.assertIn("runtime.stopped", [e["type"] for e in resumed["events"]])
            self.assertTrue(all(e["seq"] > events["cursor"] for e in resumed["events"]))
        # Closing the adapter must leave the user-owned simulator running.
        self.assertEqual(session.snapshot()["device"]["session_id"], session.session_id)

    async def test_editor_revocation(self):
        path, other, post, _, read_key = await asyncio.to_thread(self.make_server)
        original = json.loads(path.read_bytes())

        def manage(action="list", client_id=None):
            with post(
                "/mcp/access", json.dumps({"action": action, "client_id": client_id})
            ) as response:
                return json.load(response)

        with self.assertRaises(HTTPError) as denied:
            post("/mcp/access", '{"action":"resume"}', read_key)
        denied.exception.close()
        self.assertEqual(denied.exception.code, 403)
        async with connect("--attach", str(path)) as client:
            caps = (
                await client.call_tool("tab5_get_capabilities", {})
            ).structuredContent
            target = caps["capabilities"]["client_id"]
            self.assertNotEqual(target, other.client_id)
            self.assertEqual(len(manage()["clients"]), 2)
            args = {"session_id": other.session_id, "after": 0}
            manage("disable_events", target)
            self.assertTrue((await client.call_tool("tab5_get_events", args)).isError)
            self.assertFalse((await client.call_tool("tab5_get_status", {})).isError)
            self.assertIn("events", other.snapshot(0))
            manage("enable_events", target)
            self.assertFalse((await client.call_tool("tab5_get_events", args)).isError)
            self.assertFalse(manage("revoke", target)["accepting"])
            self.assertTrue((await client.call_tool("tab5_get_pin_map", {})).isError)
            for uri in ("tab5://hardware/pinmap", "tab5://docs/arduino"):
                with self.assertRaises(McpError):
                    await client.read_resource(AnyUrl(uri))
            self.assertTrue((await client.call_tool("tab5_get_status", {})).isError)
            with self.assertRaises(RuntimeError):
                Session.attach(path)
            self.assertEqual(other.snapshot()["status"]["state"], "idle")
        self.assertTrue(manage("resume")["accepting"])
        with self.assertRaises(RuntimeError):
            Session(original)
        async with connect("--attach", str(path)) as fresh:
            self.assertFalse((await fresh.call_tool("tab5_get_status", {})).isError)
            self.assertEqual(len(manage()["clients"]), 2)
        self.assertEqual(len(manage()["clients"]), 1)
        self.assertEqual(manage("revoke_all")["clients"], [])
        with self.assertRaises(RuntimeError):
            other.snapshot()
