"""Core and permission boundaries, without any optional SDK."""

import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from emulator.core.control import publish_session
from emulator.core.state import DEFAULT_INPUT, valid
from emulator.project.drafts import Drafts
from emulator.runtime.manager import RuntimeManager


class CoreTests(unittest.TestCase):
    def test_independent_runs(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "source").mkdir()
            for name in ("M5Unified.h", "M5.py", "machine.py"):
                (root / "source" / name).touch()
            first, second = RuntimeManager(root), RuntimeManager(root)
            self.assertNotEqual(first.snapshot()["device"], second.snapshot()["device"])
            seen = []

            def receive(line):
                if line.startswith(b"@p "):
                    seen.append(first.snapshot())

            first.run(
                "py",
                "print('@p 54 1')\nprint('@p 55 1')\nprint('@p 0 1 hidden')",
                DEFAULT_INPUT,
                receive,
            )
            self.assertEqual(len(seen), 3)
            for frame in seen:
                self.assertEqual(frame["gpio"]["outputs"], {"54": 1})
                self.assertEqual(frame["status"]["state"], "running")
            self.assertEqual(first.snapshot()["status"]["state"], "idle")
            self.assertEqual(first.snapshot()["gpio"], second.snapshot()["gpio"])
            self.assertFalse(valid(DEFAULT_INPUT.replace(" 1 ", " nan ")))
            self.assertFalse(valid(DEFAULT_INPUT + "0"))

    def test_control_scope_and_cleanup(self):
        client = build_opener(ProxyHandler({}))
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / ".tab5-mcp.json"
            runtime = RuntimeManager(Path(d))
            with publish_session(runtime, path):
                if os.name != "nt":
                    self.assertEqual(path.stat().st_mode & 0o077, 0)
                descriptor = json.loads(path.read_text())
                url = f"http://127.0.0.1:{descriptor['port']}"
                auth = {
                    "X-Tab5-Read": descriptor["token"],
                    "X-Tab5-Session": descriptor["session_id"],
                }
                invitation = auth
                with client.open(
                    Request(url + "/v2/connect", headers=invitation, data=b""),
                    timeout=3,
                ) as reply:
                    grant = json.load(reply)
                auth = {**auth, "X-Tab5-Read": grant["token"]}
                for route, headers, method, code in [
                    ("/v2/state", invitation, "GET", 403),
                    ("/v2/connect", auth, "POST", 403),
                    ("/v2/state", {}, "GET", 403),
                    ("/v2/state", {**auth, "X-Tab5-Session": "other"}, "GET", 403),
                    ("/v2/state", {**auth, "X-Tab5-Read": "bad"}, "GET", 403),
                    ("/v2/state", {**auth, "Origin": "http://example.org"}, "GET", 403),
                    ("/", auth, "GET", 404),
                    ("/.tab5-drafts.json", auth, "GET", 404),
                    ("/py", auth, "POST", 404),
                ]:
                    with self.assertRaises(HTTPError) as failure:
                        client.open(
                            Request(url + route, headers=headers, method=method),
                            timeout=3,
                        )
                    self.assertEqual(failure.exception.code, code)
                    failure.exception.close()
                with client.open(
                    Request(url + "/v2/state", headers=auth), timeout=3
                ) as response:
                    snapshot = json.load(response)
                    self.assertTrue(snapshot["capabilities"].pop("events"))
                    self.assertEqual(
                        snapshot["capabilities"].pop("client_id"), grant["client_id"]
                    )
                    self.assertEqual(snapshot, runtime.snapshot())
            self.assertFalse(path.exists())
            path.write_text("existing")
            with self.assertRaises(SystemExit), publish_session(runtime, path):
                self.fail("Existing descriptor was overwritten")
            self.assertEqual(path.read_text(), "existing")

    def test_resume_window(self):
        with tempfile.TemporaryDirectory() as d:
            runtime = RuntimeManager(Path(d))
            initial = runtime.snapshot()["cursor"]
            for i in range(132):
                data = DEFAULT_INPUT.split()
                data[1] = str(i + 1)
                ok, state = runtime.update_inputs(" ".join(data), i)
                self.assertTrue(ok)
            for after in (initial, state["cursor"] + 1):
                frame = runtime.events.read(after, runtime.snapshot)
                self.assertTrue(frame["reset"])
                self.assertEqual(frame["events"], [])
                self.assertEqual(frame["snapshot"]["touch"]["x"], 132)
            frame = runtime.events.read(state["cursor"] - 2, runtime.snapshot)
            self.assertFalse(frame["reset"])
            self.assertEqual(
                [event["data"]["x"] for event in frame["events"]], [131, 132]
            )
            self.assertIsNone(
                runtime.events.read(state["cursor"], runtime.snapshot, 0.01)
            )

    def test_concurrent_draft_writers(self):
        with tempfile.TemporaryDirectory() as d:
            runtime = RuntimeManager(Path(d))
            drafts = Drafts(Path(d) / "draft.json", runtime.events)
            barrier = Barrier(2)

            def save(text):
                data = {
                    "base": 0,
                    "names": ["Sketch.ino", "main.py"],
                    "code": [text, ""],
                    "index": 0,
                }
                barrier.wait(timeout=5)
                return drafts.save(data), data

            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(save, ("left", "right")))
            self.assertCountEqual(
                [status for status, _ in results], [(True, 1), (False, 1)]
            )
            winner = next(data for (ok, _), data in results if ok)
            self.assertEqual(json.loads(drafts.read()[1])["code"], winner["code"])
            self.assertEqual(drafts.save(winner), (True, 1))
            self.assertEqual(runtime.snapshot()["code_revision"], 1)
            with self.assertRaises(ValueError):
                drafts.save({**winner, "base": None})
