"""Bounded serial output and an explicitly authorized, read-only simulator client."""

from collections import deque
from dataclasses import dataclass

from . import DeviceError, DeviceInfo, DeviceSession
from ._protocol import valid_serial
from .confirmation import ConfirmOnce, require_approval
from .usb_serial import SerialTab5
from .wifi import WifiTab5


MAX_LINES = 128
MAX_BYTES = 256
# Two worst-case JSON-escaped records still fit the 4096-byte transport limit.
PAGE = 2


@dataclass(frozen=True)
class Stream:
    device: DeviceInfo
    run_id: str
    language: str


@dataclass(frozen=True)
class Page:
    stream: Stream
    cursor: int
    lines: tuple[str, ...]
    dropped: int
    eof: bool
    failure: str | None


class SerialLog:
    """Device-side buffer for a single run. Feed only serial bytes, never diagnostics."""

    def __init__(self, run_id, language):
        if not valid_serial(run_id) or language not in ("cpp", "py"):
            raise ValueError("Invalid serial stream")
        self.run_id = run_id
        self.language = language
        self._lines = deque(maxlen=MAX_LINES)
        self._pending = bytearray()
        self._count = 0
        self._failure = None
        self._error = None
        self._closed = False

    def _emit(self):
        try:
            text = self._pending.decode("utf-8")
        except UnicodeDecodeError:
            self._error = "invalid_utf8"
            return
        self._lines.append(text)
        self._count += 1
        self._pending.clear()

    def feed(self, chunk: bytes):
        if self._closed or self._error:
            raise DeviceError(self._error or "closed")
        for byte in chunk:
            if byte == 10:
                if self._pending.endswith(b"\r"):
                    self._pending.pop()
                self._emit()
                if self._error:
                    break
            elif len(self._pending) < MAX_BYTES or (len(self._pending) == MAX_BYTES and byte == 13):
                self._pending.append(byte)
            else:
                self._error = "output_limit"
                break

    def finish(self, *, failed=False):
        if self._closed:
            return
        if failed:
            self._failure = "runtime_failed"
        if not self._error and self._pending:
            if len(self._pending) > MAX_BYTES:
                self._error = "output_limit"
            else:
                self._emit()
        self._closed = True

    def describe(self):
        return {"run_id": self.run_id, "language": self.language}

    def read(self, run_id, after):
        if run_id != self.run_id:
            return {"error": "run_changed"}
        if type(after) is not int or not 0 <= after <= self._count:
            return {"error": "invalid_cursor"}
        if self._error:
            return {"error": self._error}
        oldest = self._count - len(self._lines)
        start = max(after, oldest)
        offset = start - oldest
        lines = list(self._lines)[offset:offset + PAGE]
        cursor = start + len(lines)
        eof = self._closed and cursor == self._count
        return {**self.describe(), "after": after, "cursor": cursor, "lines": lines,
                "eof": eof, "failure": self._failure if eof else None}


class SerialMonitor:
    """One approval covers a single selected connection and run until closed."""

    def __init__(self, session: DeviceSession, *, approve=None):
        self._session = session
        self._selection = session._selection
        self._device = session._current()
        self._cursor = 0
        self._closed = False
        if type(self._device) not in (SerialTab5, WifiTab5):
            raise DeviceError("unsupported")
        features = self._request("identify")
        if not isinstance(features, list) or not all(isinstance(c, str) for c in features):
            raise DeviceError("invalid_response")
        if "serial_monitor" not in features:
            raise DeviceError("unsupported")
        self._stream = self._current_stream()
        require_approval(session, self._stream, approve)
        # The program can restart while the user is reviewing the prompt.
        if isinstance(approve, ConfirmOnce) and self._current_stream() != self._stream:
            raise DeviceError("run_changed")

    def _current_stream(self):
        info = self._request("serial_status")
        if (not isinstance(info, dict) or not valid_serial(info.get("run_id"))
                or info.get("language") not in ("cpp", "py")):
            raise DeviceError("invalid_response")
        return Stream(self._device.info, info["run_id"], info["language"])

    def close(self):
        self._closed = True

    def _request(self, op, **fields):
        def send(device):
            if self._closed:
                raise DeviceError("closed")
            if device is not self._device or self._selection is not self._session._selection:
                raise DeviceError("selection_changed")
            try:
                return device._request(op, **fields)
            except TimeoutError as exc:
                raise DeviceError("timeout") from exc

        result = self._session._query(send)
        if self._closed or self._selection is not self._session._selection:
            raise DeviceError("selection_changed")
        return result

    def read(self):
        if self._closed:
            raise DeviceError("closed")
        try:
            data = self._request("serial_logs", run_id=self._stream.run_id, after=self._cursor)
            page = self._validate(data)
        except DeviceError as exc:
            if exc.reason != "timeout":
                self.close()
            raise
        self._cursor = page.cursor
        if page.eof:
            self.close()
        return page

    def _validate(self, data):
        if not isinstance(data, dict):
            raise DeviceError("invalid_response")
        if "error" in data:
            reason = data["error"]
            if reason in ("run_changed", "invalid_cursor", "output_limit", "invalid_utf8", "denied"):
                raise DeviceError(reason)
            raise DeviceError("invalid_response")
        if data.get("run_id") != self._stream.run_id or data.get("language") != self._stream.language:
            raise DeviceError("run_changed")
        lines, cursor, eof = data.get("lines"), data.get("cursor"), data.get("eof")
        if (type(data.get("after")) is not int or data["after"] != self._cursor
                or type(cursor) is not int or type(eof) is not bool
                or not isinstance(lines, list) or len(lines) > PAGE
                or cursor < self._cursor + len(lines)
                or (not lines and cursor != self._cursor)):
            raise DeviceError("invalid_response")
        failure = data.get("failure")
        if failure is not None and (not eof or failure != "runtime_failed"):
            raise DeviceError("invalid_response")
        for line in lines:
            if (not isinstance(line, str) or "\n" in line
                    or len(line.encode("utf-8", "surrogatepass")) > MAX_BYTES
                    or any(0xD800 <= ord(c) <= 0xDFFF for c in line)):
                raise DeviceError("invalid_response")
        return Page(self._stream, cursor, tuple(lines), cursor - self._cursor - len(lines), eof, failure)
