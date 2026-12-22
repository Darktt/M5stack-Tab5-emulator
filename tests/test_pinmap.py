"""The editor's offline data must match the board data used by MCP."""

import unittest

from emulator.hardware.pinmap import HTML, offline_html, pin_map


class PinMapTests(unittest.TestCase):
    def test_offline_copy(self):
        self.assertEqual(
            HTML.read_text(encoding="utf-8"),
            offline_html(),
            "Run python -B -m emulator.hardware.pinmap",
        )

    def test_board(self):
        board = pin_map()
        self.assertEqual([p["gpio"] for p in board["pins"]], list(range(55)))
        for pin in board["pins"]:
            self.assertIn(pin["status"], ("free", "shared", "used"))
            self.assertTrue(pin["purpose"])
        for connector in board["connectors"]:
            self.assertEqual(len(connector["cells"]) % connector["columns"], 0)
            for cell in connector["cells"]:
                if cell is not None:
                    if isinstance(cell, int):
                        self.assertIn(cell, range(55))
                    else:
                        self.assertIn(cell, board["fixed"])
        self.assertEqual(pin_map(23)["pins"][0]["status"], "used")
        self.assertEqual(pin_map(53)["pins"][0]["status"], "free")
        bus = pin_map(connector="M5-Bus")["connectors"][0]
        self.assertEqual(len(bus["cells"]), 30)
        self.assertEqual(bus["cells"][16:18], [31, 32])
        self.assertEqual(
            {c["name"] for c in pin_map(31)["connectors"]},
            {"M5-Bus", "ExtPort2", "COM.X"},
        )
