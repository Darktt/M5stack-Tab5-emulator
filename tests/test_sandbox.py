"""Security invariants that do not need Docker or an MCP installation."""

import base64
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import Mock, patch

from emulator.sandbox.docker import Docker, Job, Unavailable, context
from emulator.sandbox.lab import Lab


class SandboxPolicyTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "posix", "Worker uses POSIX pipe selectors")
    def test_worker_filters_and_limits_display_records(self):
        # Exercise the worker's real subprocess output path, with a stable clock
        # and only fixed synthetic records. Container preflight is tested separately.
        runner = """
import sys
from types import SimpleNamespace
from emulator.sandbox import worker

worker.time = SimpleNamespace(monotonic=lambda: 100.0)
worker.DISPLAY_RECORDS_PER_SECOND = 2
worker.execute([sys.executable, "-c", sys.argv[1]], "run", 5)
"""
        fixture = """
print("ordinary serial output")
print("@t 0 0 " + "x" * 512)
print("@b 65535")
print("@p 54 1")
print("@t 10 20 畫面")
print("@b 0")
"""
        with tempfile.TemporaryFile() as output:
            with subprocess.Popen(
                [sys.executable, "-B", "-c", runner, fixture],
                stdin=subprocess.PIPE,
                stdout=output,
            ) as worker:
                # Keep the input pipe open until the sketch has finished.
                try:
                    self.assertEqual(worker.wait(timeout=8), 0)
                finally:
                    if worker.poll() is None:
                        worker.kill()
            output.seek(0)
            messages = [json.loads(line) for line in output]
        self.assertEqual(
            messages,
            [
                {"type": "display", "record": base64.b64encode(b"@b 65535").decode()},
                {"type": "gpio", "pin": 54, "value": 1},
                {
                    "type": "display",
                    "record": base64.b64encode("@t 10 20 畫面".encode()).decode(),
                },
                {"type": "error", "phase": "run", "reason": "output_limit"},
            ],
        )

    def test_build_allowlist(self):
        with tarfile.open(fileobj=io.BytesIO(context())) as archive:
            self.assertEqual(
                sorted(archive.getnames()),
                [
                    "Dockerfile", "M5.py", "M5Unified.h", "Preferences.h",
                    "WebServer.h", "machine.py", "settings.py", "worker.py",
                ],
            )
            self.assertTrue(all(file.isfile() for file in archive))

    @patch("emulator.sandbox.docker.shutil.which", return_value="docker")
    @patch.dict("os.environ", DOCKER_HOST="tcp://example.invalid:2375")
    def test_refuse_remote(self, _):
        with self.assertRaises(Unavailable):
            Docker()

    @patch("emulator.sandbox.docker.sp.Popen")
    def test_failed_preflight_withholds_source(self, popen):
        proc = popen.return_value
        proc.stdout = io.BytesIO(b'{"type":"started"}\n')
        backend = Mock(cli=["docker"], env={}, image="placeholder")
        notify = Mock()
        result = Job(backend).execute(
            {"action": "run", "code": "sketch_canary"}, notify
        )
        self.assertEqual(result["phase"], "sandbox")
        notify.assert_not_called()
        proc.stdin.write.assert_not_called()
        args = popen.call_args.args[0]
        self.assertNotIn("sketch_canary", " ".join(args))
        self.assertTrue(
            {
                "--network=none",
                "--read-only",
                "--cap-drop=ALL",
                "--pids-limit=32",
                "--memory=512m",
            }.issubset(args)
        )

    @patch("emulator.sandbox.lab.Docker")
    def test_private_revisions_and_limits(self, _):
        with Lab() as lab, Lab() as other:
            lab.set_code("py", "print('sketch_canary')", 0)
            self.assertEqual(other.get_code()["code"], "")
            self.assertNotIn("sketch_canary", str(lab.snapshot(0)))
            with self.assertRaises(ValueError):
                lab.set_code("py", "pass", 0)
            with self.assertRaises(ValueError):
                lab.set_code("py", "測" * 33334, 1)
            with self.assertRaises(ValueError):
                lab.imu(False, float("nan"), 0, 0)
            with self.assertRaises(ValueError):
                lab.touch(1280, 0)
            lab.gpio(53, 1, "input")
            self.assertEqual(other.snapshot()["gpio"]["inputs"], {})
            self.assertEqual(
                lab.wait_gpio(1, 54, 1, 999, 0)["reason"], "invalid_cursor"
            )
