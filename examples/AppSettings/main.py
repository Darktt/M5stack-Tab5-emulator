# tab5-app: weather
# On hardware, connect Wi-Fi first and select the device's listening address.
import M5
import os
import json
import socket

env = getattr(os, "getenv", lambda name: None)
port = int(env("TAB5_WEB_PORT") or 80)
address = "127.0.0.1"  # Change to the interface IP only on a trusted device network.
path = (env("TAB5_APP_DIR") or ".") + "/weather.json"
M5.begin()
try:
    with open(path) as f:
        config = json.loads(f.read())
except OSError:
    config = {"mins": 10, "key": ""}


def display_status():
    M5.Lcd.fillScreen(0)
    M5.Lcd.drawString("Weather dashboard", 60, 60)
    M5.Lcd.drawString("API key: " + ("set" if config["key"] else "missing"), 60, 110)
    M5.Lcd.drawString("Refresh (min): " + str(config["mins"]), 60, 160)


def page():
    html = """<!doctype html><html lang="zh-Hant"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>天氣看板設定</title>
<style>body{background:#edf3f5;color:#153149;font:17px system-ui;max-width:460px;margin:8vh auto;padding:20px}form{background:white;padding:24px;border-radius:18px}input,button{font:inherit;padding:12px;border:1px solid #b9cbd4;border-radius:9px;width:100%;box-sizing:border-box;margin:8px 0 20px}button{background:#086b62;color:white;cursor:pointer}small{color:#536879}</style>
<small>TAB5　/　MicroPython</small><h1>天氣看板設定</h1>
<form method="post" action="/save" autocomplete="off">
<label>更新間隔（分鐘）<input type="number" name="mins" min="1" max="60" required value="{{mins}}"></label>
<label>API key<input type="password" name="key" maxlength="128" placeholder="留空保留現有金鑰"></label>
<p>{{status}}</p><button>儲存設定</button><small>示範用途，請使用測試金鑰。本機以明文保存。</small></form></html>"""
    state = "已設定金鑰" if config["key"] else "尚未設定金鑰"
    return html.replace("{{mins}}", str(int(config["mins"]))).replace("{{status}}", state)


def decode(value):
    parts = value.replace(b'+', b' ').split(b'%')
    result = parts[0]
    for part in parts[1:]:
        if len(part) < 2:
            raise ValueError()
        result += bytes([int(part[:2], 16)]) + part[2:]
    return result.decode()


def route(method, target, body):
    if method == b"GET" and target == b"/":
        return 200, page()
    if method == b"GET" and target == b"/api/status":
        return 200, json.dumps({"configured": bool(config["key"]), "mins": config["mins"]})
    if method == b"POST" and target == b"/save":
        form = {}
        for pair in body.split(b"&"):
            k, v = pair.split(b"=", 1)
            form[decode(k)] = decode(v)
        mins = int(form.get("mins", "0"))
        key = form.get("key", "")
        if not 1 <= mins <= 60 or len(key.encode()) > 128:
            return 400, "Invalid settings"
        updated = {"mins": mins, "key": key or config["key"]}
        with open(path, "w") as f:
            f.write(json.dumps(updated))
        config.update(updated)
        display_status()
        return 200, "<meta charset=utf-8><p>已儲存設定</p><a href='/'>返回設定</a>"
    return 404, "Not found"


def request(conn):
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = conn.recv(512)
        if not chunk or len(data) > 8192:
            raise ValueError()
        data += chunk
    head, body = data.split(b"\r\n\r\n", 1)
    lines = head.split(b"\r\n")
    method, target, version = lines[0].split()
    headers = {}
    for line in lines[1:]:
        k, v = line.split(b":", 1)
        headers[k.lower()] = v.strip()
    host = headers.get(b"host", b"")
    if address == "127.0.0.1" and host != ("127.0.0.1:" + str(port)).encode():
        return 403, "Forbidden"
    if headers.get(b"origin", b"http://" + host) != b"http://" + host or headers.get(b"sec-fetch-site") == b"cross-site":
        return 403, "Forbidden"
    size = int(headers.get(b"content-length", b"0"))
    if not 0 <= size <= 2048:
        raise ValueError()
    while len(body) < size:
        chunk = conn.recv(size - len(body))
        if not chunk:
            raise ValueError()
        body += chunk
    return route(method, target, body[:size])


display_status()
listener = socket.socket()
listener.bind(socket.getaddrinfo(address, port)[0][-1])
listener.listen(4)
if env("TAB5_WEB_PORT"):
    print("@web")
while True:
    conn, peer = listener.accept()
    try:
        conn.settimeout(4)
        try:
            code, text = request(conn)
        except ValueError:
            code, text = 400, "Invalid request"
        except OSError:
            code, text = 500, "Request failed"
        payload = text.encode()
        mime = "application/json" if text.startswith("{") else "text/html"
        header = "HTTP/1.0 %d Response\r\nContent-Type: %s; charset=utf-8\r\nCache-Control: no-store\r\nX-Frame-Options: DENY\r\nContent-Length: %d\r\n\r\n" % (code, mime, len(payload))
        # Some MicroPython ports only provide write() for full socket writes.
        data = header.encode() + payload
        if hasattr(conn, "sendall"):
            conn.sendall(data)
        else:
            conn.write(data)
    except OSError:
        pass
    finally:
        conn.close()
