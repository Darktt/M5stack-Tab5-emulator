"""Fixed AppSettings checks inside a disposable container. No host web listener."""

import http.client
import json
import os
import secrets
import selectors
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlencode


DATA = Path("/work/settings")
MAX_RESPONSE = 16384
ROUTES = {("GET", "/"), ("GET", "/api/status"), ("POST", "/save")}
STAGES = ("initial", "save", "invalid", "retain", "restart")


def check(condition):
    if not condition:
        raise ValueError("settings check failed")


def wait_ready(process):
    pending = b""
    deadline = time.monotonic() + 4
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        while len(pending) < 65536:
            if not selector.select(max(0, deadline - time.monotonic())):
                raise TimeoutError()
            chunk = os.read(process.stdout.fileno(), 4096)
            check(chunk)
            pending += chunk
            if b"@web\n" in pending.splitlines(keepends=True):
                return
    raise ValueError("readiness limit exceeded")


@contextmanager
def application(command, port):
    env = {
        "PATH": "/usr/bin:/bin",
        "TMPDIR": "/work",
        "HOME": "/work",
        "MICROPYPATH": "/opt/tab5",
        "TAB5_APP_DIR": str(DATA),
        "TAB5_WEB_PORT": str(port),
        "LC_ALL": "C",
    }
    with subprocess.Popen(
        command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, env=env,
    ) as process:
        try:
            wait_ready(process)
            yield
        finally:
            process.kill()
            process.wait(timeout=2)


def arduino(method, route, fields):
    # The WebServer shim consumes a single atomic request in /work.
    token = secrets.token_hex(12)
    lines = [token, method, route]
    for name, value in fields.items():
        lines.extend((name, value))
    temp = Path("app-request.tmp")
    temp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    temp.replace("app-request")
    response = Path("response-" + token)
    deadline = time.monotonic() + 3
    while not response.exists():
        if time.monotonic() >= deadline:
            raise TimeoutError()
        time.sleep(0.01)
    with response.open("rb") as stream:
        raw = stream.read(MAX_RESPONSE + 1)
    response.unlink()
    check(len(raw) <= MAX_RESPONSE)
    status, mime, body = raw.split(b"\n", 2)
    return int(status), mime.decode("ascii"), body


def micropython(port, method, route, fields):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        connection.request(
            method, route, urlencode(fields),
            {"Content-Type": "application/x-www-form-urlencoded"},
        )
        with connection.getresponse() as response:
            body = response.read(MAX_RESPONSE + 1)
            check(len(body) <= MAX_RESPONSE)
            return response.status, response.getheader("Content-Type", ""), body
    except http.client.HTTPException as exc:
        raise ValueError("invalid settings response") from exc
    finally:
        connection.close()


def request(port, method, route, status=200, **fields):
    check(port in (None, 18080, 18081))
    check((method, route) in ROUTES)
    check(set(fields) == ({"mins", "key"} if method == "POST" else set()))
    for value in fields.values():
        check(isinstance(value, str) and len(value.encode()) <= 128)
        check(not any(c in value for c in "\r\n\0"))
    if port:
        result = micropython(port, method, route, fields)
    else:
        result = arduino(method, route, fields)
    actual, mime, body = result
    check(actual == status)
    if status == 200:
        expected = "application/json" if route == "/api/status" else "text/html"
        check(mime.split(";")[0] == expected)
    return body


def verify(port, minutes, key):
    page = request(port, "GET", "/").decode()
    check('action="/save"' in page and 'name="key"' in page)
    check(f'value="{minutes}"' in page)
    check(("已設定金鑰" if key else "尚未設定金鑰") in page)
    check(not key or key not in page)
    status = json.loads(request(port, "GET", "/api/status"))
    check(status == {"configured": bool(key), "mins": minutes})
    if key:
        if port:
            with (DATA / "weather.json").open("rb") as stream:
                stored = json.loads(stream.read(2049))
            check(stored == {"mins": minutes, "key": key})
        else:
            for name, value in (("key", key), ("mins", str(minutes))):
                with (DATA / "ns-weather" / ("k-" + name)).open("rb") as stream:
                    check(stream.read(129) == value.encode())


def replay(command, language, progress):
    # Only synthetic values are created here. Neither keys nor bodies leave the job.
    key = "fake+&%=" + secrets.token_hex(12)
    port = 18080 if language == "py" else None
    progress("initial")
    DATA.mkdir()
    with application(command, port):
        verify(port, 10, "")
        progress("save")
        check(key.encode() not in request(port, "POST", "/save", mins="17", key=key))
        verify(port, 17, key)
        progress("invalid")
        request(port, "POST", "/save", 400, mins="61", key="fake-rejected")
        verify(port, 17, key)
        progress("retain")
        request(port, "POST", "/save", mins="23", key="")
        verify(port, 23, key)
    progress("restart")
    # Use a fresh loopback port to avoid waiting for TCP TIME_WAIT.
    if port:
        port += 1
    with application(command, port):
        verify(port, 23, key)
