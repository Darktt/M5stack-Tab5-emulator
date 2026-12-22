"""Opt-in loopback telemetry. This listener has no editor or execution routes."""

import json
import os
import re
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler

from emulator.core.access import Access
from emulator.core.http import LimitedServer


@contextmanager
def read_only_control(runtime, access=None):
    session = runtime.state.session_id
    access = access or Access(session)

    class Control(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def dispatch(self):
            events = re.fullmatch(r"/v2/events\?after=([0-9]{1,18})", self.path)
            action = {
                ("POST", "/v2/connect"): "connect",
                ("DELETE", "/v2/connection"): "disconnect",
                ("GET", "/v2/state"): "state",
            }.get((self.command, self.path))
            if self.command == "GET" and events:
                action = "events"
            if (
                not action
                or self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}"
            ):
                return self.send_error(404)
            if (
                "Origin" in self.headers
                or self.headers.get("X-Tab5-Session") != session
            ):
                return self.send_error(403)
            key = self.headers.get("X-Tab5-Read", "")
            try:
                if action == "connect":
                    result = access.connect(key)
                else:
                    grant = access.authorize(key, action)
                    if action == "disconnect":
                        result = {"session_id": session}
                    else:
                        result = (
                            runtime.events.read(int(events[1]), runtime.snapshot)
                            if events
                            else runtime.snapshot()
                        )
                        state = result["snapshot"] if events else result
                        state["capabilities"]["events"] = grant.events
                        state["capabilities"]["client_id"] = grant.client_id
            except PermissionError:
                return self.send_error(403)
            except OverflowError:
                return self.send_error(429)
            body = json.dumps(result).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST = do_DELETE = dispatch

    with LimitedServer(("127.0.0.1", 0), Control) as listener:
        thread = threading.Thread(
            target=listener.serve_forever, args=(0.1,), daemon=True
        )
        thread.start()
        try:
            yield {
                "version": 2,
                "port": listener.server_port,
                "token": access.invitation,
                "session_id": session,
            }
        finally:
            access.manage("revoke_all")
            listener.shutdown()
            thread.join()


@contextmanager
def publish_session(runtime, path):
    access = Access(runtime.state.session_id)
    with read_only_control(runtime, access) as descriptor:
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

            def rotate(invitation):
                # A replaced descriptor must never be overwritten or unlinked.
                if path.is_symlink() or not os.path.samestat(identity, path.lstat()):
                    raise OSError("Session descriptor changed")
                with path.open("r+", encoding="ascii") as stream:
                    if not os.path.samestat(identity, os.fstat(stream.fileno())):
                        raise OSError("Session descriptor changed")
                    json.dump({**descriptor, "token": invitation}, stream)
                    stream.truncate()

            access.publish = rotate
            yield access
        finally:
            with access.lock:
                access.manage("revoke_all")
                try:
                    if os.path.samestat(identity, path.lstat()):
                        path.unlink()
                except FileNotFoundError:
                    pass
