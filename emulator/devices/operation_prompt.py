"""Plain-text review of one simulated deployment or serial log request."""

import re

from . import DeviceError, DeviceSession
from ._protocol import MODEL, valid_serial
from .confirmation import ConfirmOnce
from .deployment import Deployment, MAX_BYTES, TARGETS
from .serial_monitor import Stream
from .usb_serial import SerialTab5
from .wifi import WifiTab5


def _summary(device, expected):
    transport = {SerialTab5: "USB Serial", WifiTab5: "Wi-Fi"}.get(type(device))
    if not transport:
        raise DeviceError("unsupported")
    if type(expected) not in (Deployment, Stream):
        raise DeviceError("invalid_summary")
    if device.info.model != MODEL or not valid_serial(device.info.device_id):
        raise DeviceError("invalid_summary")

    # Display only known labels and validated identifiers, never the request repr.
    lines = ["模擬裝置操作確認", f"通道　{transport}", f"型號　{device.info.model}",
             f"序號　{device.info.device_id}"]
    if isinstance(expected, Deployment):
        if (not isinstance(expected.operation, str) or expected.operation not in TARGETS
                or TARGETS[expected.operation] != expected.target
                or type(expected.size) is not int or not 0 < expected.size <= MAX_BYTES
                or not isinstance(expected.sha256, str)
                or not re.fullmatch(r"[0-9a-f]{64}", expected.sha256)):
            raise DeviceError("invalid_summary")
        action = {"arduino_flash": "燒錄 Arduino C++ 韌體",
                  "micropython_upload": "上傳 MicroPython 程式"}[expected.operation]
        lines.extend([f"操作　{action}", f"目標　{expected.target}",
                      f"大小　{expected.size} 位元組", f"SHA-256　{expected.sha256}"])
    else:
        if expected.language not in ("cpp", "py") or not valid_serial(expected.run_id):
            raise DeviceError("invalid_summary")
        language = "Arduino C++" if expected.language == "cpp" else "MicroPython"
        lines.extend(["操作　讀取序列日誌", f"語言　{language}", f"執行編號　{expected.run_id}"])
    return "\n".join(lines)


def terminal_confirm(summary: str) -> bool:
    """Explicitly opt into a local terminal prompt. Closing it never grants access."""
    try:
        return input(f"{summary}\n輸入「確認」以繼續，按 Enter 取消。\n> ") == "確認"
    except (EOFError, KeyboardInterrupt):
        return False


class OperationPrompt(ConfirmOnce):
    """Show the same reviewed text only while the bound operation is still valid."""

    def __init__(self, session: DeviceSession, expected: Deployment | Stream, ask):
        summary = _summary(session._current(), expected)
        super().__init__(session, expected, lambda request: callable(ask) and ask(summary))
        self._summary = summary

    @property
    def summary(self):
        return self._summary
