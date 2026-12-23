"""Run a sketch and capture its display without a browser or MCP."""

import argparse
import importlib.util
import json
import subprocess
import sys
import time
from pathlib import Path
from tempfile import NamedTemporaryFile

from emulator.hardware.display import HEIGHT, WIDTH
from emulator.sandbox.lab import Lab

LANGUAGES = {".ino": "cpp", ".cpp": "cpp", ".py": "py"}


def wait_for_display(lab, run_id, cursor, wait_ms):
    deadline = time.monotonic() + wait_ms / 1000
    while True:
        result = lab.snapshot(cursor)
        snapshot = result["snapshot"]
        last = snapshot["last_result"]
        finished = last is not None and last["run_id"] == run_id
        if finished and last.get("error"):
            error = last["error"]
            location = f" at line {error['line']}" if "line" in error else ""
            raise RuntimeError(f"{error['phase']} failed: {error['reason']}{location}")
        if result["reset"]:
            raise RuntimeError("Display event cursor expired")
        if any(
            event["type"] == "display.updated" and event["run_id"] == run_id
            for event in result["events"]
        ):
            return
        if finished:
            raise RuntimeError("Program finished before producing the expected display update")

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError("Timed out waiting for a display update")
        cursor = result["cursor"]
        time.sleep(min(remaining, 0.025))


def save_png(path, data):
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=".tab5-", delete=False) as output:
            temporary = Path(output.name)
            output.write(data)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="UTF-8 sketch (.ino, .cpp or .py)")
    parser.add_argument("--png", type=Path, required=True, help="Write the initial frame, or the updated frame after a tap")
    parser.add_argument("--tap", type=int, nargs=2, metavar=("X", "Y"))
    parser.add_argument("--before-png", type=Path, help="Also write the frame before a tap")
    parser.add_argument("--tap-ms", type=int, default=150, help="Tap duration (20–2000 ms)")
    parser.add_argument("--wait-ms", type=int, default=5000, help="Timeout per frame (1–10000 ms)")
    args = parser.parse_args(argv)

    language = LANGUAGES.get(args.source.suffix.lower())
    if language is None:
        parser.error("Source must end in .ino, .cpp or .py")
    if args.before_png and not args.tap:
        parser.error("--before-png requires --tap")
    if args.tap and not (0 <= args.tap[0] < WIDTH and 0 <= args.tap[1] < HEIGHT):
        parser.error(f"Tap coordinates must be within {WIDTH} × {HEIGHT}")
    if not 20 <= args.tap_ms <= 2000 or not 1 <= args.wait_ms <= 10000:
        parser.error("Use --tap-ms 20–2000 and --wait-ms 1–10000")

    try:
        paths = [args.png] if not args.before_png else [args.before_png, args.png]
        if any(path.suffix.lower() != ".png" for path in paths):
            parser.error("Output paths must end in .png")
        if len({path.resolve() for path in [args.source, *paths]}) != 1 + len(paths):
            parser.error("The source and PNG paths must be distinct")

        if importlib.util.find_spec("PIL") is None:
            parser.error("Install Pillow>=10.1 for PNG output")
        with args.source.open("rb") as source:
            code = source.read(100001).decode("utf-8")
        with Lab() as lab:
            revision = lab.set_code(language, code, 0)["code_revision"]
            cursor = lab.snapshot()["cursor"]
            run_id = lab.start("run", revision)["run_id"]
            wait_for_display(lab, run_id, cursor, args.wait_ms)

            frames = []
            if args.before_png:
                frames.append(lab.capture_screen(run_id))
            if args.tap:
                pressed = lab.tap(*args.tap, duration_ms=args.tap_ms)
                if pressed["run_id"] != run_id:
                    raise RuntimeError("Program finished before the tap")
                wait_for_display(lab, run_id, pressed["cursor"], args.wait_ms)
            frames.append(lab.capture_screen(run_id))

        captures = []
        for path, (metadata, data) in zip(paths, frames):
            save_png(path, data)
            captures.append({**metadata, "path": str(path)})
        print(json.dumps({"language": language, "captures": captures}))
    except KeyboardInterrupt:
        print("Tab5 CLI interrupted", file=sys.stderr)
        return 130
    except (OSError, ValueError, RuntimeError, KeyError, subprocess.SubprocessError) as exc:
        print(f"Tab5 CLI: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
