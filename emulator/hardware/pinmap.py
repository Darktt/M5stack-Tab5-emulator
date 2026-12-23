"""Board metadata shared with the offline HTML. No interpreter or device required."""

import json
from pathlib import Path

SOURCE = Path(__file__).with_name("pinmap.json")
HTML = SOURCE.parents[2] / "source" / "Tab5.html"
MARKER = '<script id="tab5-pinmap" type="application/json">\n'


def pin_map(pin=None, connector=None):
    board = json.loads(SOURCE.read_text(encoding="utf-8"))
    if pin is not None and (type(pin) is not int or not 0 <= pin < len(board["pins"])):
        raise ValueError("GPIO must be in 0..54")
    if connector is not None:
        board["connectors"] = [
            c
            for c in board["connectors"]
            if c["name"].casefold() == connector.casefold()
        ]
        if not board["connectors"]:
            raise ValueError(
                "Unknown connector. Choose M5-Bus, PORT.A, ExtPort1, ExtPort2 or COM.X."
            )
        cells = board["connectors"][0]["cells"]
        board["pins"] = [p for p in board["pins"] if p["gpio"] in cells]
        if pin is not None and pin not in cells:
            raise ValueError("GPIO is not on this connector")
    if pin is not None:
        board["pins"] = [p for p in board["pins"] if p["gpio"] == pin]
        board["connectors"] = [c for c in board["connectors"] if pin in c["cells"]]
    if pin is not None or connector is not None:
        board["fixed"] = {
            k: v
            for k, v in board["fixed"].items()
            if any(k in c["cells"] for c in board["connectors"])
        }
    return board


def offline_html():
    before, after = HTML.read_text(encoding="utf-8").split(MARKER)
    _, rest = after.split("</script>", 1)
    data = SOURCE.read_text(encoding="utf-8")
    json.loads(data)
    if "<" in data:
        raise ValueError("Pin map must contain plain text")
    return before + MARKER + data + "</script>" + rest


if __name__ == "__main__":
    HTML.write_text(offline_html(), encoding="utf-8")
