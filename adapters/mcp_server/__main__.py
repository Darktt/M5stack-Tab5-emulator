"""Optional stdio adapter. Only explicit Attach can observe the user's session."""

import argparse
import json
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from . import Session


def serve(session):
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
        return read("status", "touch", "imu", "gpio", "output_pins")

    @mcp.tool(annotations=readonly)
    def tab5_get_capabilities() -> dict[str, object]:
        """Check local language support and read-only permissions."""
        return read("capabilities")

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
    mcp.run(transport="stdio")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--attach", type=Path, metavar="SESSION_FILE")
    args = parser.parse_args()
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
