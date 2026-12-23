import argparse
import base64
import json
import os
import secrets
import signal
import sys
import webbrowser
from contextlib import nullcontext
from http.server import BaseHTTPRequestHandler
from pathlib import Path

source = Path(__file__).resolve().parent
root = source.parent
if __package__ in (None, ""):
    sys.path.insert(0, str(root))

from emulator.core.control import publish_session
from emulator.core.http import LimitedServer
from emulator.project.drafts import Drafts
from emulator.project.files import file_lock, file_op
from emulator.runtime.manager import RuntimeManager, compiler, micro


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def headers_for(self, mime="text/plain", status=200, run_id=None):
        self.send_response(status)
        if run_id:
            self.send_header("X-Run-ID", str(run_id))
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()

    def do_GET(self):
        if self.headers.get("Host") != host:
            return self.send_error(404)
        if self.path in ("/examples/cpp", "/examples/py"):
            filename = "AppSettings.ino" if self.path.endswith("cpp") else "main.py"
            self.headers_for()
            self.wfile.write(
                (root / "examples" / "AppSettings" / filename).read_bytes()
            )
            return
        if self.path != "/":
            return self.send_error(404)
        revision, raw = drafts.read()
        data = base64.b64encode(raw)
        self.headers_for("text/html")
        self.wfile.write(
            (source / "Tab5.html")
            .read_bytes()
            .replace(b"__LOCAL_KEY__", token.encode())
            .replace(b"__WORKSPACE_MODE__", runtime.workspace.mode.encode())
            .replace(b"__MCP_ENABLED__", b"yes" if access else b"no")
            .replace(b"__DRAFT_DATA__", data)
            .replace(b"__CODE_REVISION__", str(revision).encode())
            .replace(b"__PY_ENGINE__", b"MicroPython" if micro else b"CPython")
        )

    def respond(self, data, status=200):
        self.headers_for("application/json", status)
        self.wfile.write(json.dumps(data).encode())

    def stream_events(self):
        cursor = self.headers.get("Last-Event-ID")
        if cursor is not None:
            if not cursor.isdecimal() or len(cursor) > 18:
                return self.send_error(400)
            cursor = int(cursor)
        self.headers_for("text/event-stream")
        self.connection.settimeout(15)
        try:
            # The initial snapshot also confirms that the connection is live.
            timeout = 0
            while True:
                frame = runtime.events.read(cursor, runtime.snapshot, timeout)
                if frame is None:
                    self.wfile.write(b": heartbeat\n\n")
                else:
                    cursor = frame["cursor"]
                    self.wfile.write(
                        f"id: {cursor}\ndata: {json.dumps(frame)}\n\n".encode()
                    )
                self.wfile.flush()
                timeout = 5
        except OSError:
            pass

    def do_POST(self):
        if (
            self.headers.get("Host") != host
            or self.headers.get("Origin") != url
            or self.headers.get("X-Key") != token
        ):
            return self.send_error(403)
        try:
            n = int(self.headers.get("Content-Length", 0))
        except ValueError:
            return self.send_error(400)
        if self.path == "/mcp/access":
            if access is None:
                return self.send_error(404)
            if not 0 < n <= 1024:
                return self.send_error(413)
            try:
                x = json.loads(self.rfile.read(n))
                if not isinstance(x, dict):
                    raise TypeError
                data = access.manage(x["action"], x.get("client_id"))
            except (TypeError, ValueError, KeyError):
                return self.send_error(400)
            except OSError:
                return self.send_error(409)
            return self.respond(data)
        if self.path in ("/file/open", "/file/save"):
            if runtime.workspace.mode != "personal":
                return self.send_error(403)
            if not 0 < n <= 700000:
                return self.send_error(413)
            try:
                x = json.loads(self.rfile.read(n))
                with file_lock:
                    result = file_op(self.path.split("/")[-1], x)
            except OSError:
                result = {"error": "無法存取檔案，請確認資料夾權限及可用空間。"}
            except (ValueError, KeyError, TypeError, AttributeError) as e:
                result = {"error": str(e)}
            self.headers_for("application/json")
            self.wfile.write(json.dumps(result).encode())
            return
        if self.path == "/events":
            return self.stream_events()
        if self.path == "/draft/read":
            revision, raw = drafts.read()
            return self.respond(
                {"code_revision": revision, "draft": json.loads(raw) if raw else None}
            )
        if self.path == "/draft":
            if not 0 < n <= 1500000:
                return self.send_error(413)
            try:
                ok, revision = drafts.save(json.loads(self.rfile.read(n)))
            except (TypeError, ValueError):
                return self.send_error(400)
            except OSError:
                return self.send_error(500)
            return self.respond({"code_revision": revision}, 200 if ok else 409)
        if not 0 <= n <= runtime.limits.source_bytes:
            return self.send_error(413)
        try:
            code = self.rfile.read(n).decode()
            if self.path == "/pins":
                if "X-Input-Revision" not in self.headers:
                    return self.send_error(428)
                ok, snapshot = runtime.update_inputs(
                    code,
                    int(self.headers["X-Input-Revision"]),
                    json.loads(self.headers.get("X-Outputs", "null")),
                )
                return self.respond(snapshot, 200 if ok else 409)
            if self.path == "/stop":
                run_id = self.headers.get("X-Run-ID")
                ok = runtime.stop(int(run_id) if run_id is not None else None)
                return self.respond(runtime.snapshot(), 200 if ok else 409)
        except ValueError:
            return self.send_error(400)
        if self.path not in ("/cpp", "/py"):
            return self.send_error(404)
        runtime.run(
            self.path[1:],
            code,
            self.headers.get("X-Pins", ""),
            self.wfile.write,
            on_begin=lambda run_id: self.headers_for(run_id=run_id),
            use_panel=self.headers.get("X-Shared-Panel") == "1",
        )


def main():
    global host, url, runtime, drafts, access, token
    token = secrets.token_hex(32)
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--mcp-readonly", action="store_true", help="開啟選用的本機唯讀狀態介面"
    )
    parser.add_argument(
        "--temporary",
        action="store_true",
        help="為手動測試建立暫存草稿和獨立應用資料，結束即清除",
    )
    args = parser.parse_args()
    if os.name == "posix":

        def shutdown(signum, frame):
            raise KeyboardInterrupt

        signal.signal(signal.SIGTERM, shutdown)
    runtime = RuntimeManager(root, mode="temporary" if args.temporary else "personal")
    drafts = Drafts(runtime.workspace.data / ".tab5-drafts.json", runtime.events)
    descriptor = root / (
        f".tab5-mcp-{runtime.state.session_id}.json"
        if args.temporary
        else ".tab5-mcp.json"
    )
    control = (
        publish_session(runtime, descriptor) if args.mcp_readonly else nullcontext()
    )
    with (
        runtime,
        LimitedServer(("127.0.0.1", 0), Handler, limit=24) as srv,
        control as access,
    ):
        host = "127.0.0.1:" + str(srv.server_port)
        url = "http://" + host
        print("C++:", compiler or "not found")
        print("Python:", micro or "CPython compatibility mode")
        if args.mcp_readonly:
            print("已啟用 MCP 唯讀連線，連線檔為", descriptor.name)
        if args.temporary:
            print("暫存工作階段，按 Ctrl+C 關閉服務並刪除測試資料。")
        print(url, flush=True)
        if not os.getenv("TEST_ONLY"):
            webbrowser.open(url)
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            runtime.stop()


if __name__ == "__main__":
    main()
