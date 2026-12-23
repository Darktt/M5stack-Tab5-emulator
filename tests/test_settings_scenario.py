"""Exercise the bundled AppSettings routes in fresh Docker containers."""

import os
import unittest
from pathlib import Path
from unittest.mock import patch

from emulator.core.state import DEFAULT_INPUT
from emulator.sandbox import settings
from emulator.sandbox.docker import Docker, Job
from tests.sandbox_scenario import container_exists


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "AppSettings"
SKETCHES = {"cpp": "AppSettings.ino", "py": "main.py"}


class SettingsPolicyTests(unittest.TestCase):
    def test_invalid_requests_never_reach_app(self):
        with patch.object(settings, "micropython") as send:
            for method, target, form in (
                ("GET", "http://example.invalid/", {}),
                ("GET", "/draft/read", {}),
                ("GET", "/save", {}),
                ("POST", "/save", {"mins": "5", "key": "x\nextra"}),
                ("POST", "/save", {"mins": "5", "key": "x" * 129}),
                ("POST", "/save", {"mins": "5", "key": "", "path": "other"}),
            ):
                with self.subTest(method=method, target=target):
                    with self.assertRaises(ValueError):
                        settings.request(18080, method, target, **form)
            with self.assertRaises(ValueError):
                settings.request(8080, "GET", "/")
            send.assert_not_called()

    def test_oversized_response(self):
        with patch.object(settings.http.client, "HTTPConnection") as connect:
            response = connect.return_value.getresponse.return_value.__enter__.return_value
            response.read.return_value = b"x" * (settings.MAX_RESPONSE + 1)
            with self.assertRaises(ValueError):
                settings.request(18080, "GET", "/")
            response.read.assert_called_once_with(settings.MAX_RESPONSE + 1)
            connect.return_value.close.assert_called_once()


@unittest.skipUnless(os.getenv("TAB5_TEST_SANDBOX") == "1", "Requires Linux Docker")
class SettingsScenarioTests(unittest.TestCase):
    def setUp(self):
        self.backend = Docker()
        self.addCleanup(self.backend.close)

    def replay(self, language, code):
        job = Job(self.backend)
        stages = []
        try:
            result = job.execute(
                {"action": "settings", "language": language, "code": code, "pins": DEFAULT_INPUT},
                stages.append,
            )
        finally:
            self.assertFalse(container_exists(self.backend, job.name), "Leaked settings container")
        self.assertEqual(stages, [
            {"type": "settings", "stage": name}
            for name in ("initial", "save", "invalid", "retain", "restart")
        ], result)
        return result

    def test_restart_and_fresh_case(self):
        for language, filename in SKETCHES.items():
            code = (EXAMPLE / filename).read_text(encoding="utf-8")
            for attempt in (1, 2):
                with self.subTest(language=language, attempt=attempt):
                    self.assertEqual(self.replay(language, code), {"type": "done"})

    def test_lost_settings_on_restart(self):
        # Keep the actual save route, but discard saved state on the next startup.
        for language, filename in SKETCHES.items():
            with self.subTest(language=language):
                code = (EXAMPLE / filename).read_text(encoding="utf-8")
                if language == "py":
                    code = code.replace("with open(path) as f:", "with open('missing.json') as f:")
                else:
                    code = code.replace("  displayStatus();\n  server.on(",
                                        '  prefs.remove("key");\n  displayStatus();\n  server.on(', 1)
                self.assertEqual(self.replay(language, code), {
                    "type": "error", "phase": "settings", "stage": "restart", "reason": "failed",
                })
