"""Optional stdio adapter. AI operation never attaches to a personal editor."""

import argparse
import importlib.util
import json
import subprocess
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from emulator.hardware.pinmap import pin_map

from . import Session


def serve(session, *, ai=False):
    mcp = FastMCP("Tab5", log_level="WARNING")
    readonly = ToolAnnotations(
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )

    def read(*fields):
        state = session.snapshot()
        return {
            "session_id": state["device"]["session_id"],
            "device_id": state["device"]["device_id"],
            "state_revision": state["state_revision"],
            "code_revision": state["code_revision"],
            "input_revision": state["input_revision"],
            "cursor": state["cursor"],
            **{key: state[key] for key in fields},
        }

    @mcp.tool(annotations=readonly)
    def tab5_list_devices() -> dict[str, object]:
        """List the single authorized virtual Tab5."""
        return {"devices": [session.snapshot()["device"]]}

    @mcp.tool(annotations=readonly)
    def tab5_get_status() -> dict[str, object]:
        """Read runtime status, touch, IMU and GPIO together. Use the cursor and session_id to resume events."""
        fields = ["status", "touch", "imu", "gpio", "output_pins"]
        if ai:
            fields.append("last_result")
        return read(*fields)

    @mcp.tool(annotations=readonly)
    def tab5_get_capabilities() -> dict[str, object]:
        """Check language support, permissions and sandbox availability."""
        return read("capabilities")

    @mcp.tool(annotations=readonly)
    def tab5_get_pin_map(
        pin: int | None = None, connector: str | None = None
    ) -> dict[str, object]:
        """Inspect all GPIOs, a GPIO number (0–54), or M5-Bus, PORT.A, ExtPort1, ExtPort2 or COM.X. Connector cells are row-major, not GPIO numbers by position."""
        return {**read(), "pinmap": pin_map(pin, connector)}

    @mcp.tool(annotations=readonly)
    def tab5_list_gpio() -> dict[str, object]:
        """Read configured digital inputs and observed outputs of the current run."""
        return read("gpio", "output_pins")

    @mcp.tool(annotations=readonly)
    def tab5_get_display_info() -> dict[str, object]:
        """Read the virtual display size and orientation."""
        return read("display")

    @mcp.tool(annotations=readonly)
    def tab5_get_events(session_id: str, after: int) -> dict[str, object]:
        """Read events since a status cursor. If reset is true, use snapshot. Save cursor for the next call."""
        if session_id != session.session_id or not 0 <= after < 10**18:
            raise ValueError("Invalid session or cursor. Read tab5_get_status first.")
        return session.snapshot(after)

    def register(uri, field):
        @mcp.resource("tab5://" + uri, name=field, mime_type="application/json")
        def resource() -> str:
            return json.dumps(read(field))

    for uri, field in {
        "device/info": "device",
        "device/capabilities": "capabilities",
        "runtime/status": "status",
        "hardware/gpio": "gpio",
        "hardware/imu": "imu",
        "hardware/touch": "touch",
        "display/info": "display",
    }.items():
        register(uri, field)

    @mcp.resource("tab5://hardware/pinmap", name="pinmap", mime_type="application/json")
    def board_map() -> str:
        """Tab5 GPIO functions, reservations and connector layouts."""
        return json.dumps(tab5_get_pin_map(), ensure_ascii=False)

    def document(name, description):
        # Register only bundled documents. Never resolve a path supplied by a client.
        body = (Path(__file__).resolve().parents[2] / "doc" / "mcp" / (name + ".md")).read_text(
            encoding="utf-8"
        )

        @mcp.resource(
            "tab5://docs/" + name,
            name=name,
            description=description,
            mime_type="text/markdown",
        )
        def resource() -> str:
            session.snapshot()  # Check expiry and revocation even for static resources.
            return body

    document("arduino", "Arduino C++ API、應用設定及觸控範例")
    document("micropython", "MicroPython API、CPython 相容模式及觸控範例")
    document("limitations", "模擬器限制、權限及實機移植注意事項")
    if ai:
        from .actions import register_actions

        register_actions(mcp, session, readonly)
    mcp.run(transport="stdio")


def main():
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--ai",
        action="store_true",
        help="Launch a private Docker sandbox with AI tools",
    )
    modes.add_argument("--attach", type=Path, metavar="SESSION_FILE")
    args = parser.parse_args()
    if args.ai:
        from emulator.sandbox.lab import Lab

        if importlib.util.find_spec("PIL") is None:
            parser.error("AI screenshots require Pillow. Run the optional MCP installer.")

        try:
            lab = Lab()
        except (
            OSError,
            RuntimeError,
            ValueError,
            KeyError,
            subprocess.SubprocessError,
        ):
            parser.error(
                "AI sandbox unavailable. Start local Linux Docker and run python -B -m emulator.sandbox.docker. No host fallback."
            )
        with lab:
            serve(lab, ai=True)
        return
    if args.attach is not None:
        try:
            session = Session.attach(args.attach)
        except (ValueError, OSError, RuntimeError):
            parser.error("Cannot attach to the selected read-only Tab5 session.")
        with session:
            serve(session)
        return

    # Launch owns a blank virtual device. No editor, project files or program execution.
    from emulator.core.control import read_only_control
    from emulator.runtime.manager import RuntimeManager

    with (
        RuntimeManager(
            Path(__file__).resolve().parents[2], mode="automation"
        ) as runtime,
        read_only_control(runtime) as descriptor,
        Session(descriptor) as session,
    ):
        serve(session)


if __name__ == "__main__":
    main()
