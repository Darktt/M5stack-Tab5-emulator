"""A loopback-only origin per running app. No IDE routes or credentials."""
import http.server
import os
import secrets
import threading
import time
import urllib.parse
from pathlib import Path

from emulator.core.http import LimitedServer


class ArduinoRequest(http.server.BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(4)

    def log_message(self, *args):
        pass

    def dispatch(self):
        with self.server.mutex:
            self.forward()

    def forward(self):
        port = self.server.server_port
        host = '127.0.0.1:%d' % port
        if self.headers.get('Host') != host:
            return self.send_error(403)
        if self.headers.get('Origin') not in (None, 'http://' + host):
            return self.send_error(403)
        if self.headers.get('Sec-Fetch-Site') == 'cross-site':
            return self.send_error(403)
        try:
            url = urllib.parse.urlsplit(self.path)
            args = urllib.parse.parse_qsl(url.query, keep_blank_values=True, max_num_fields=64)
            if self.command == 'POST':
                size = int(self.headers.get('Content-Length', '-1'))
                if not 0 <= size <= 8192:
                    return self.send_error(413)
                body = self.rfile.read(size).decode()
                if self.headers.get_content_type() == 'application/x-www-form-urlencoded':
                    args.extend(urllib.parse.parse_qsl(body, keep_blank_values=True, max_num_fields=64))
                else:
                    args.append(('plain', body))
            fields = [secrets.token_hex(12), self.command, url.path]
            for name, value in args:
                fields.extend((name, value))
            if any('\n' in v or '\r' in v or '\0' in v for v in fields):
                return self.send_error(400)
            folder = self.server.folder
            request = folder / 'app-request'
            temp = folder / 'app-request.tmp'
            response = folder / ('response-' + fields[0])
            temp.write_bytes(('\n'.join(fields) + '\n').encode())
            os.replace(temp, request)
            until = time.monotonic() + 5
            while not response.exists():
                if self.server.done.is_set():
                    return
                if time.monotonic() > until:
                    request.unlink(missing_ok=True)
                    return self.send_error(504)
                time.sleep(.01)
            with response.open('rb') as stream:
                raw = stream.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                response.unlink()
                return self.send_error(502, 'App response exceeds 1 MiB')
            status, mime, payload = raw.split(b'\n', 2)
            response.unlink()
            if not 100 <= int(status) < 600 or b'\r' in mime:
                raise ValueError()
        except (ValueError, OSError):
            return self.send_error(400)
        self.send_response(int(status))
        self.send_header('Content-Type', mime.decode('ascii'))
        self.send_header('Content-Length', str(len(payload)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Referrer-Policy', 'same-origin')
        self.end_headers()
        self.wfile.write(payload)

    do_GET = do_POST = dispatch


def start_bridge(folder):
    server = LimitedServer(('127.0.0.1', 0), ArduinoRequest)
    server.mutex = threading.Lock()
    server.folder = Path(folder)
    server.done = threading.Event()
    threading.Thread(target=server.serve_forever, args=(.05,), daemon=True).start()
    return server
