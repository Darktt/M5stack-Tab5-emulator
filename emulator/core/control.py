"""Opt-in loopback telemetry. This listener has no editor or execution routes."""

import json
import os
import re
import secrets
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


@contextmanager
def read_only_control(runtime):
    token = secrets.token_hex(32)
    session = runtime.snapshot()["device"]["session_id"]

    class Control(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            events = re.fullmatch(r"/v1/events\?after=([0-9]{1,18})", self.path)
            if (self.path != "/v1/state" and not events) or self.headers.get(
                "Host"
            ) != f"127.0.0.1:{self.server.server_port}":
                return self.send_error(404)
            key = self.headers.get("X-Tab5-Read", "")
            if (
                "Origin" in self.headers
                or not secrets.compare_digest(key.encode(), token.encode())
                or self.headers.get("X-Tab5-Session") != session
            ):
                return self.send_error(403)
            result = (
                runtime.events.read(int(events[1]), runtime.snapshot)
                if events
                else runtime.snapshot()
            )
            body = json.dumps(result).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), Control) as listener:
        thread = threading.Thread(target=listener.serve_forever, daemon=True)
        thread.start()
        try:
            yield {
                "version": 1,
                "port": listener.server_port,
                "token": token,
                "session_id": session,
            }
        finally:
            listener.shutdown()
            thread.join()


@contextmanager
def publish_session(runtime, path):
    with read_only_control(runtime) as descriptor:
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            raise SystemExit(
                "已有 .tab5-mcp.json。請先關閉原本的服務，確認檔案已失效再移除。"
            ) from None
        identity = os.fstat(fd)
        try:
            with os.fdopen(fd, "w", encoding="ascii") as stream:
                json.dump(descriptor, stream)
            yield
        finally:
            try:
                if os.path.samestat(identity, path.lstat()):
                    path.unlink()
            except FileNotFoundError:
                pass
