"""Write tools only registered for a freshly probed, private Linux sandbox."""

import base64
import json
import time
from typing import Literal

from mcp.types import CallToolResult, ImageContent, TextContent, ToolAnnotations
from pydantic import StrictInt


def register_actions(mcp, lab, readonly):
    change = ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, openWorldHint=False
    )
    replace = ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, openWorldHint=False
    )

    @mcp.tool(annotations=readonly)
    def tab5_get_code() -> dict[str, object]:
        """Read only this AI session's volatile sketch and code_revision."""
        return lab.get_code()

    @mcp.tool(annotations=replace)
    def tab5_set_code(
        language: Literal["cpp", "py"], code: str, base_revision: StrictInt
    ) -> dict[str, object]:
        """Replace this session's test sketch. First call tab5_get_code for the current revision."""
        return lab.set_code(language, code, base_revision)

    @mcp.tool(annotations=change)
    def tab5_compile(code_revision: StrictInt) -> dict[str, object]:
        """Compile the specified revision in a fresh container. No program execution."""
        return lab.start("compile", code_revision)

    @mcp.tool(annotations=change)
    def tab5_run(code_revision: StrictInt) -> dict[str, object]:
        """Rebuild and run the test sketch in a new isolated container. Returns run_id."""
        return lab.start("run", code_revision)

    @mcp.tool(annotations=replace)
    def tab5_stop(run_id: StrictInt) -> dict[str, object]:
        """Stop this exact job and destroy its container."""
        return lab.stop(run_id)

    @mcp.tool(annotations=readonly)
    def tab5_capture_screen(run_id: StrictInt) -> CallToolResult:
        """Capture the latest rendered frame for this exact AI run as an image/png."""
        metadata, png = lab.capture_screen(run_id)
        return CallToolResult(
            structuredContent=metadata,
            content=[
                TextContent(type="text", text=json.dumps(metadata)),
                ImageContent(
                    type="image",
                    mimeType="image/png",
                    data=base64.b64encode(png).decode("ascii"),
                ),
            ],
        )

    @mcp.tool(annotations=readonly)
    def tab5_get_errors() -> dict[str, object]:
        """Read the last sanitized diagnostic for the current code revision, if any."""
        state = lab.snapshot()
        result = state["last_result"] or {}
        return {
            "code_revision": state["code_revision"],
            "run_id": result.get("run_id"),
            "error": result.get("error"),
        }

    @mcp.tool(annotations=change)
    def tab5_configure_gpio(
        pin: StrictInt, mode: Literal["input", "output", "remove"], value: StrictInt = 0
    ) -> dict[str, object]:
        """Configure one virtual pin (0..54). Only inputs accept an initial HIGH."""
        return lab.gpio(pin, value, mode)

    @mcp.tool(annotations=change)
    def tab5_set_gpio(pin: StrictInt, value: StrictInt) -> dict[str, object]:
        """Set a configured input to 0 or 1. Use the returned cursor for tab5_wait_for_gpio."""
        return lab.gpio(pin, value)

    @mcp.tool(annotations=readonly)
    def tab5_wait_for_gpio(
        run_id: StrictInt,
        pin: StrictInt,
        value: StrictInt,
        after: StrictInt,
        timeout_ms: StrictInt = 2000,
    ) -> dict[str, object]:
        """Wait up to 10 seconds for a program output transition after the specified event cursor."""
        return lab.wait_gpio(run_id, pin, value, after, timeout_ms)

    @mcp.tool(annotations=change)
    def tab5_set_acceleration(x: float, y: float, z: float) -> dict[str, object]:
        """Set the three accelerometer axes, each within ±2 g."""
        return lab.imu(False, x, y, z)

    @mcp.tool(annotations=change)
    def tab5_set_gyroscope(x: float, y: float, z: float) -> dict[str, object]:
        """Set angular velocity in degrees/second, each axis within ±360."""
        return lab.imu(True, x, y, z)

    @mcp.tool(annotations=change)
    def tab5_press(x: StrictInt, y: StrictInt) -> dict[str, object]:
        """Press or move the single virtual touch at x=0..1279, y=0..719."""
        return lab.touch(x, y)

    @mcp.tool(annotations=change)
    def tab5_release() -> dict[str, object]:
        """Release the active virtual touch."""
        return lab.touch()

    @mcp.tool(annotations=change)
    def tab5_tap(
        x: StrictInt, y: StrictInt, duration_ms: StrictInt = 100
    ) -> dict[str, object]:
        """Hold the point for 20..2000 ms and release it."""
        if not 20 <= duration_ms <= 2000:
            raise ValueError("Invalid duration")
        pressed = lab.touch(x, y)
        try:
            time.sleep(duration_ms / 1000)
        finally:
            lab.touch()
        return pressed
