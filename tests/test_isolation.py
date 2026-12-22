"""Exercise isolated project roots, permissions, revocation, expiration and budgets."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from emulator.core.access import Access
from emulator.core.state import DEFAULT_INPUT
from emulator.project.drafts import Drafts
from emulator.runtime.limits import Limits
from emulator.runtime.manager import RuntimeManager

ROOT = Path(__file__).resolve().parents[1]


class IsolationTests(unittest.TestCase):
    def execute(self, runtime, code, language="py"):
        output = bytearray()
        runtime.run(language, code, DEFAULT_INPUT, output.extend)
        self.assertEqual(runtime.snapshot()["status"]["state"], "idle")
        self.assertIsNone(runtime.process)
        return output.decode(errors="replace")

    def test_temporary_same_app_and_draft(self):
        code = """# tab5-app: same
import os
path=os.path.join(os.environ['TAB5_APP_DIR'],'test')
assert 'TAB5_FAKE_PARENT_SECRET' not in os.environ
try:
    with open(path) as f:print(f.read())
except FileNotFoundError:print("blank")
with open(path,'w') as f:f.write("saved")
"""
        with (
            patch.dict(os.environ, TAB5_FAKE_PARENT_SECRET="sentinel"),
            patch("emulator.runtime.manager.micro", None),
            RuntimeManager(ROOT, mode="temporary") as a,
            RuntimeManager(ROOT, mode="temporary") as b,
        ):
            one, two = a.workspace.data, b.workspace.data
            self.assertNotEqual(one, two)
            self.assertEqual(self.execute(a, code), "@ready\nblank\n")
            self.assertEqual(self.execute(a, code), "@ready\nsaved\n")
            self.assertEqual(self.execute(b, code), "@ready\nblank\n")
            draft = Drafts(one / ".tab5-drafts.json", a.events)
            draft.save(
                {"base": 0, "index": 0, "code": ["A", "B"], "names": ["a.ino", "b.py"]}
            )
            self.assertEqual(
                Drafts(two / ".tab5-drafts.json", b.events).read(), (0, b"")
            )
        self.assertFalse(one.exists())
        self.assertFalse(two.exists())
        with self.assertRaises(PermissionError):
            self.execute(a, code)

    def test_temporary_cpp(self):
        with RuntimeManager(ROOT, mode="temporary") as runtime:
            result = self.execute(
                runtime,
                "#include <cstdlib>\nvoid setup(){std::exit(0);}\nvoid loop(){}",
                "cpp",
            )
            self.assertEqual(result, "@ready\n")

    def test_automation_cannot_start_or_change_hardware(self):
        with (
            RuntimeManager(ROOT, mode="automation") as runtime,
            patch("emulator.runtime.manager.sp.Popen") as popen,
        ):
            folder = runtime.workspace.data
            for language in ("py", "cpp"):
                with self.assertRaises(PermissionError):
                    self.execute(runtime, "", language)
            with self.assertRaises(PermissionError):
                runtime.update_inputs(DEFAULT_INPUT, 0)
            self.assertFalse(runtime.snapshot()["capabilities"]["execute"])
            popen.assert_not_called()
        self.assertFalse(folder.exists())

    def test_runtime_limits(self):
        for limits, code, lang, reason in [
            (Limits(run_seconds=0.3), "import time\ntime.sleep(5)", "py", "timeout"),
            (Limits(output_bytes=64), "print('z'*256)", "py", "output_limit"),
            (Limits(output_lines=2), "print('a\\nb\\nc')", "py", "output_limit"),
            (
                Limits(compiler_bytes=10),
                '#error "diagnostic over limit"\n',
                "cpp",
                "compiler_output_limit",
            ),
        ]:
            with (
                self.subTest(reason=reason),
                RuntimeManager(ROOT, mode="temporary", limits=limits) as runtime,
            ):
                result = self.execute(runtime, code, lang)
                events = runtime.events.read(0, runtime.snapshot)["events"]
                self.assertEqual(events[-1]["data"]["reason"], reason, result)
                self.assertLess(len(result), 256)
                if lang == "py":
                    self.assertTrue(result.endswith("Exit 1"))
                with self.assertRaises(ValueError):
                    self.execute(runtime, "x" * 100001)

    def test_close_during_execution(self):
        started = Event()
        with (
            ThreadPoolExecutor(max_workers=1) as executor,
            RuntimeManager(ROOT, mode="temporary") as runtime,
        ):
            folder = runtime.workspace.data
            run = executor.submit(
                runtime.run,
                "py",
                "import time\ntime.sleep(8)",
                DEFAULT_INPUT,
                lambda line: started.set(),
            )
            self.assertTrue(started.wait(5))
            self.assertFalse(runtime.stop(9999))
            runtime.close()
            run.result(timeout=2)
            self.assertFalse(folder.exists())

    def test_session_permissions_and_budget(self):
        now = 100
        access = Access("test", clock=lambda: now)
        invitation = access.invitation
        tokens = [
            access.connect(invitation)["token"] for _ in range(access.MAX_CLIENTS)
        ]
        with self.assertRaises(OverflowError):
            access.connect(invitation)
        for action in ("run", "file", "draft", "edit", "stop", "manage", "gpio"):
            with self.assertRaises(PermissionError):
                access.authorize(tokens[0], action)
        for _ in range(access.REQUESTS_PER_SECOND):
            access.authorize(tokens[0], "state")
        with self.assertRaises(OverflowError):
            access.authorize(tokens[0], "state")
        access.authorize(tokens[1], "state")
        now += 1
        access.authorize(tokens[0], "state")
        report = json.dumps(access.manage())
        for secret in [invitation, *tokens]:
            self.assertNotIn(secret, report)
        now += access.TTL
        for token in tokens:
            with self.assertRaises(PermissionError):
                access.authorize(token, "state")
        self.assertFalse(access.manage()["clients"])

    @unittest.skipUnless(os.name == "posix", "Graceful SIGTERM on POSIX")
    def test_temporary_server_shutdown(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for name in (
                "server.py",
                "Tab5.html",
                "machine.py",
                "M5.py",
                "M5Unified.h",
            ):
                shutil.copy(ROOT / name, folder)
            shutil.copytree(
                ROOT / "emulator",
                folder / "emulator",
                ignore=shutil.ignore_patterns("__pycache__"),
            )
            personal = folder / ".tab5-drafts.json"
            personal.write_text('{"code":"private"}')
            server = subprocess.Popen(
                [sys.executable, "-B", "server.py", "--temporary", "--mcp-readonly"],
                stdout=subprocess.PIPE,
                cwd=folder,
                env=dict(os.environ, TEST_ONLY="1", MICROPYTHON="__use_cpython__"),
                encoding="utf-8",
            )
            try:
                url = next(
                    line.strip()
                    for line in server.stdout
                    if line.startswith("http://127.0.0.1")
                )
                http = build_opener(ProxyHandler({}))
                with http.open(url, timeout=5) as page:
                    html = page.read().decode()
                key = re.search(r"const key='([a-f0-9]{64})'", html)[1]
                headers = {"X-Key": key, "Origin": url}
                self.assertIn('id="savedData"></script>', html)
                self.assertEqual(len(list(folder.glob(".tab5-mcp-*.json"))), 1)
                with self.assertRaises(HTTPError) as denied:
                    http.open(Request(url + "/file/save", b"{}", headers), timeout=5)
                self.assertEqual(denied.exception.code, 403)
                denied.exception.close()
                program = b"# tab5-app: demo\nimport os,time\nprint(os.environ['TAB5_APP_DIR'])\ntime.sleep(15)"
                with http.open(
                    Request(url + "/py", program, headers), timeout=5
                ) as run:
                    self.assertEqual(run.readline().strip(), b"@ready")
                    path = Path(run.readline().strip().decode())
                    self.assertTrue(path.is_dir())
                    self.assertEqual(path.name, "app-demo")
                    server.terminate()
                    self.assertEqual(server.wait(timeout=8), 0)
                self.assertFalse(path.exists())
                self.assertFalse(list(folder.glob(".tab5-mcp-*.json")))
                self.assertEqual(personal.read_text(), '{"code":"private"}')
            finally:
                server.stdout.close()
                if server.poll() is None:
                    server.kill()
                    server.wait(timeout=5)
