import hashlib
import json
import os
import secrets
import shutil
import subprocess as sp
import sys
import tempfile
import threading
from pathlib import Path

root = Path(__file__).resolve().parents[2]
file_lock = threading.Lock()
files = {}


def choose_file(action, name):
    if sys.platform != "darwin":
        dialog = "import tkinter as tk,sys,json\nfrom tkinter import filedialog\nw=tk.Tk()\nw.withdraw()\nw.attributes('-topmost',True)\nif sys.argv[1]=='open':\n path=filedialog.askopenfilename(parent=w,title='Tab5',filetypes=[('Tab5','*.ino *.py'),('All','*')])\nelse:\n name=sys.argv[2]\n path=filedialog.asksaveasfilename(parent=w,title='Tab5',initialfile=name,defaultextension='.'+name.split('.')[-1])\nw.destroy()\nprint(json.dumps(path or ''))\n"
        r = sp.run(
            [sys.executable, "-I", "-c", dialog, action, name],
            check=False,
            capture_output=True,
        )
        if r.returncode:
            raise ValueError(
                "選檔需要桌面環境與 Python Tk。請安裝 tkinter，或使用支援直接選檔的瀏覽器。"
            )
        return json.loads(r.stdout)
    script = 'on run argv\n  activate\n  try\n    if (item 1 of argv) is "open" then\n      set picked to choose file with prompt "Tab5 — 開啟 .ino 或 .py 程式"\n    else\n      set picked to choose file name with prompt "Tab5 — 儲存程式（請保留副檔名）" default name (item 2 of argv)\n    end if\n    return POSIX path of picked\n  on error number -128\n    return ""\n  end try\nend run\n'
    r = sp.run(
        ["/usr/bin/osascript", "-", action, name],
        input=script,
        text=True,
        check=False,
        capture_output=True,
    )
    if r.returncode:
        raise ValueError("無法開啟 macOS 檔案對話框，請檢查終端機權限。")
    return r.stdout.removesuffix("\n")


def contents(p):
    if p.is_symlink() or not p.is_file() or p.stat().st_size > 100000:
        raise ValueError("請選擇 100 KB 以內的普通檔案。")
    return p.read_bytes()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def file_op(action, x):
    if not isinstance(x, dict):
        raise TypeError("請求格式錯誤")
    h = x.get("handle")
    if action == "save" and h:
        if h not in files:
            raise ValueError("檔案連結已失效，請另存新檔。")
        p, expected = files[h]
    else:
        proposed = Path(x.get("name", "")).name
        chosen = choose_file(action, proposed)
        if not chosen:
            return {"cancel": True}
        p = Path(chosen)
        if (
            not p.is_absolute()
            or p.is_symlink()
            or p.suffix.lower() not in (".ino", ".py")
        ):
            raise ValueError("請選擇 .ino 或 .py 檔案，並保留副檔名。")
        h = secrets.token_hex(24)
        expected = None
    parent = p.parent.resolve()
    if any(
        parent.is_relative_to(root / sub)
        for sub in ("source", "emulator", "adapters", ".venv-mcp")
    ) or (
        parent == root
        and p.name.lower()
        in (
            "server.py",
            "tab5_mcp.py",
            "app_web.py",
            "machine.py",
            "m5.py",
        )
    ):
        raise ValueError("請勿選擇模擬器本身的程式檔。")
    if action == "open":
        data = contents(p)
        try:
            source = data.decode("utf-8-sig")
        except UnicodeError:
            raise ValueError("請使用 UTF-8 編碼。")
    else:
        if p.suffix.lower() != x["ext"]:
            raise ValueError("請保留原程式語言的副檔名。")
        data = x["source"].encode()
        if len(data) > 100000:
            raise ValueError("程式超過 100 KB，無法儲存。")
        if expected:
            current = digest(contents(p)) if p.exists() else "missing"
            if current != expected and current != x.get("confirmed"):
                return {"conflict": current}
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(dir=p.parent, delete=False) as f:
                tmp = Path(f.name)
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            if p.exists():
                shutil.copymode(p, tmp)
            os.replace(tmp, p)
        finally:
            if tmp:
                tmp.unlink(missing_ok=True)
    files[h] = (p, digest(data))
    result = {"name": p.name, "handle": h}
    if action == "open":
        result["source"] = source
    return result
