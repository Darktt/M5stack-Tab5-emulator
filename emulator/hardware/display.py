"""Render the Tab5 display commands emitted by the C++ and MicroPython shims.

Feed complete UTF-8 lines from a single run, as produced by RuntimeManager.run.
The native browser preview reads the same commands in Tab5.html.
"""

import re
from io import BytesIO
from math import isqrt

WIDTH, HEIGHT = 1280, 720
_INTEGER = re.compile(rb"[+-]?[0-9]{1,10}")
_COMMAND_FIELDS = {b"@b": 1, b"@r": 5, b"@c": 4, b"@t": 2}


class FrameBuffer:
    """An opt-in, run-local RGB888 display with a fixed landscape orientation."""

    def __init__(self, language):
        if language not in ("cpp", "py"):
            raise ValueError("unsupported display language")

        # The ordinary emulator and read-only MCP do not need Pillow at runtime.
        from PIL import Image, ImageDraw, ImageFont

        self.language = language
        self.image = Image.new("RGB", (WIDTH, HEIGHT), "black")
        self._draw = ImageDraw.Draw(self.image)
        self._font = ImageFont.load_default(size=18)

    def png(self):
        """Return the current frame as PNG bytes."""
        output = BytesIO()
        self.image.save(output, format="PNG")
        return output.getvalue()

    def feed(self, line):
        """Apply one drawing command. Return False for logs or invalid commands."""
        line = line.removesuffix(b"\n").removesuffix(b"\r")
        command, _, arguments = line.partition(b" ")
        count = _COMMAND_FIELDS.get(command)
        if count is None:
            return False

        fields = arguments.split(b" ", count)
        text = None
        if command == b"@t" and len(fields) == count + 1:
            text = fields.pop().decode("utf-8", errors="replace")
        if len(fields) != count or not all(_INTEGER.fullmatch(field) for field in fields):
            return False
        values = [int(field) for field in fields]
        if any(not -(2**31) <= value < 2**31 for value in values):
            return False

        if command == b"@t":
            if text is None:
                return False
            x, y = values
            # Canvas uses a baseline 16 pixels below the supplied y coordinate.
            baseline = y + 16
            left, top, right, bottom = self._font.getbbox(text, anchor="ls")
            if (
                x + left < WIDTH
                and x + right > 0
                and baseline + top < HEIGHT
                and baseline + bottom > 0
            ):
                self._draw.text(
                    (x, baseline), text, fill="white", font=self._font, anchor="ls"
                )
            return True

        color = self._rgb(values.pop())
        if color is None:
            return False
        if command == b"@b":
            self.image.paste(color, (0, 0, WIDTH, HEIGHT))
        elif command == b"@r":
            self._rect(*values, color)
        else:
            self._circle(*values, color)
        return True

    def _rgb(self, value):
        if self.language == "py":
            if 0 <= value <= 0xFFFFFF:
                return (value >> 16, (value >> 8) & 255, value & 255)
        elif 0 <= value <= 0xFFFF:
            return (
                ((value >> 11) * 255 + 15) // 31,
                (((value >> 5) & 63) * 255 + 31) // 63,
                ((value & 31) * 255 + 15) // 31,
            )
        return None

    def _rect(self, x, y, width, height, color):
        # Canvas also draws rectangles with negative dimensions.
        left, right = sorted((x, x + width))
        top, bottom = sorted((y, y + height))
        left, right = max(0, left), min(WIDTH, right)
        top, bottom = max(0, top), min(HEIGHT, bottom)
        if left < right and top < bottom:
            self.image.paste(color, (left, top, right, bottom))

    def _circle(self, x, y, radius, color):
        # Test pixel centers for coverage. Only visit visible rows.
        for row in range(max(0, y - radius), min(HEIGHT, y + radius)):
            offset = 2 * (row - y) + 1
            half_width = (isqrt(4 * radius**2 - offset**2) + 1) // 2
            left, right = max(0, x - half_width), min(WIDTH, x + half_width)
            if left < right:
                self.image.paste(color, (left, row, right, row + 1))
