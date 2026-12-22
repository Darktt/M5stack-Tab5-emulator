import hashlib
import os
import re
import shutil
import socket
import subprocess as sp
import sys
import tempfile
import threading
import time
from pathlib import Path

from emulator.core.events import Events
from emulator.core.state import DEFAULT_INPUT, HardwareState, valid

windows = os.name == "nt"
compiler = shutil.which(os.environ.get("CXX", "")) or next(
    (
        shutil.which(c)
        for c in (("g++", "clang++") if windows else ("clang++", "g++"))
        if shutil.which(c)
    ),
    None,
)
micro = shutil.which(os.environ.get("MICROPYTHON", "micropython"))


class RuntimeManager:
    def __init__(self, root):
        self.root = root
        self.lock = threading.RLock()
        self.job = None
        self.app_active = False
        self.generation = 0
        self.state = HardwareState()
        self.events = Events(self.lock, self.state)
        self.events.publish("device.started", "core")

    def _kill(self):
        if self.job:
            try:
                self.job[0].kill()
            except ProcessLookupError:
                pass
            self.job = None

    def _end(self, reason):
        self._kill()
        if self.state.run_id is not None:
            run_id = self.state.run_id
            if self.app_active:
                self.events.publish("app_web.stopped", "runtime")
                self.app_active = False
            pressed = self.state.touch["pressed"]
            self.state.reset()
            if pressed:
                self.events.publish(
                    "touch.changed", "runtime", run_id=run_id, **self.state.touch
                )
            self.events.publish(
                "runtime.stopped", "runtime", run_id=run_id, reason=reason
            )

    def stop(self, run_id=None):
        with self.lock:
            if run_id is not None and run_id != self.state.run_id:
                return False
            self.generation += 1
            self._end("stopped")
            return True

    def snapshot(self):
        with self.lock:
            return {
                **self.state.snapshot(bool(compiler), bool(micro)),
                "cursor": self.events.sequence,
                "code_revision": self.events.code_revision,
            }

    def update_inputs(self, data, base, output_pins=None):
        if not valid(data) or (
            output_pins is not None
            and not (
                isinstance(output_pins, list)
                and len(output_pins) <= 55
                and all(
                    type(n) is int and 0 <= n < 55 and data.split()[9 + n] == "-1"
                    for n in output_pins
                )
                and len(set(output_pins)) == len(output_pins)
            )
        ):
            raise ValueError
        with self.lock:
            if base != self.state.input_revision:
                return False, self.snapshot()
            state = self.state
            gpio = (state.gpio["inputs"], state.output_pins)
            imu, touch = state.imu, state.touch
            if self.job:
                self._write_inputs(self.job[1], data)
            self.state.inputs(data, output_pins)
            if gpio != (state.gpio["inputs"], state.output_pins):
                self.events.publish(
                    "gpio.changed",
                    "panel",
                    inputs=state.gpio["inputs"],
                    output_pins=state.output_pins,
                )
            for field, old in (("imu", imu), ("touch", touch)):
                current = getattr(state, field)
                if old != current:
                    self.events.publish(field + ".changed", "panel", **current)
            return True, self.snapshot()

    @staticmethod
    def _write_inputs(folder, data):
        p = folder / "tmpinput"
        p.write_text(data, encoding="ascii")
        for retry in range(20):
            try:
                p.replace(folder / "pins")
                break
            except PermissionError:
                if retry == 19:
                    raise
                time.sleep(0.003)

    def run(self, language, code, initial, write, on_begin=None, use_panel=False):
        if language not in ("cpp", "py"):
            raise ValueError("unsupported language")
        if not valid(initial):
            initial = DEFAULT_INPUT
        with self.lock:
            self._end("replaced")
            if use_panel and self.state.last_input:
                initial = self.state.last_input
            self.generation += 1
            current = self.generation
            self.state.begin(current, language, initial)
            self.events.publish("runtime.starting", "runtime", language=language)
        reason = "failed"
        try:
            if on_begin:
                on_begin(current)
            reason = self._execute(current, language, code, initial, write) or "failed"
        finally:
            with self.lock:
                if current == self.generation:
                    if reason in ("failed", "error", "timeout"):
                        kind = (
                            "compiler.error"
                            if reason == "failed" and language == "cpp"
                            else "runtime.error"
                        )
                        self.events.publish(kind, "runtime", reason=reason)
                    self._end(reason)

    def _execute(self, current, language, code, initial, write):
        root = self.root
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            for f in ["M5Unified.h", "machine.py", "M5.py"]:
                shutil.copy(root / f, p)
            env = os.environ.copy()
            marker = re.match(
                r"\s*(?://|#)\s*tab5-app:\s*([A-Za-z0-9_-]{1,48})[ \t]*\r?$",
                code,
                re.MULTILINE,
            )
            app_id = (
                marker[1] if marker else hashlib.sha256(code.encode()).hexdigest()[:24]
            )
            data_dir = root / ".tab5-apps" / language / ("app-" + app_id)
            if marker or "Preferences.h" in code or "TAB5_APP_DIR" in code:
                try:
                    data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
                except OSError:
                    return write("無法建立應用程式資料夾".encode())
                env["TAB5_APP_DIR"] = str(data_dir)
            bridge = None
            if language == "py":
                with socket.socket() as sock:
                    sock.bind(("127.0.0.1", 0))
                    web_port = sock.getsockname()[1]
                env["TAB5_WEB_PORT"] = str(web_port)
            (p / "pins").write_text(initial)
            if language == "cpp":
                for filename in ("WebServer.h", "Preferences.h"):
                    if (root / filename).is_file():
                        shutil.copy(root / filename, p)
                if not compiler:
                    return write(
                        "找不到 C++17 編譯器。請安裝 g++ 或 clang++ 並加入 PATH。".encode()
                    )
                exe = "app.exe" if windows else "app"
                (p / "main.cpp").write_text(
                    '#include <M5Unified.h>\n#line 1 "Tab5.ino"\n'
                    + code
                    + "\nint main(){setbuf(stdout,nullptr);setup();for(;;){loop();delay(1);}}",
                    encoding="utf-8",
                )
                try:
                    r = sp.run(
                        [compiler, "-std=c++17", "-I.", "main.cpp", "-o", exe],
                        cwd=d,
                        check=False,
                        stdout=sp.PIPE,
                        stderr=sp.STDOUT,
                        timeout=30,
                        env=dict(os.environ, LC_ALL="C"),
                    )
                except (sp.TimeoutExpired, OSError) as e:
                    return write(str(e).encode())
                if r.returncode:
                    return write(r.stdout[:8000])
                cmd = [str(p / exe)]
            else:
                (p / "main.py").write_text(code, encoding="utf-8")
                if micro:
                    cmd = [micro, "main.py"]
                else:
                    (p / "compat.py").write_text(
                        'import time,runpy\nstart=time.monotonic()\ntime.sleep_ms=lambda ms:time.sleep(ms/1000)\ntime.ticks_ms=lambda:int((time.monotonic()-start)*1000)\ntime.ticks_diff=lambda a,b:a-b\nrunpy.run_path("main.py",run_name="__main__")\n',
                        encoding="utf-8",
                    )
                    cmd = [sys.executable, "-X", "utf8", "-u", "compat.py"]
            with self.lock:
                if current != self.generation:
                    return
                (p / "pins").write_text(self.state.last_input, encoding="ascii")
                try:
                    proc = sp.Popen(
                        cmd,
                        cwd=d,
                        env=env,
                        stdout=sp.PIPE,
                        stderr=sp.STDOUT,
                        start_new_session=not windows,
                        stdin=sp.DEVNULL,
                    )
                except OSError as e:
                    return write(str(e).encode())
                self.job = (proc, p)
                self.state.started()
                self.events.publish("runtime.started", "runtime", language=language)

            timed_out = False

            def finish(timeout=False):
                nonlocal timed_out
                with self.lock:
                    if self.job and self.job[0] is proc:
                        timed_out = timeout
                        self._kill()

            timer = threading.Timer(120, finish, args=(True,))
            timer.start()
            try:
                write(b"@ready\n")
                for i, line in enumerate(iter(lambda: proc.stdout.readline(4096), b"")):
                    if i >= 100000:
                        break
                    if line.startswith(b"@p "):
                        with self.lock:
                            if current == self.generation:
                                result = self.state.output(line)
                                if result:
                                    self.events.publish(
                                        "gpio.changed",
                                        "runtime",
                                        pin=result[0],
                                        value=result[1],
                                    )
                    if line.strip() == b"@web":
                        if language == "cpp" and not bridge:
                            from app_web import start_bridge

                            bridge = start_bridge(p)
                            web_port = bridge.server_port
                        with self.lock:
                            if current == self.generation and not self.app_active:
                                self.app_active = True
                                self.events.publish("app_web.started", "runtime")
                        line = f"@app-url {web_port}\n".encode()
                    write(line.replace(b"\r\n", b"\n"))
            except OSError:
                pass
            finally:
                timer.cancel()
                finish()
                proc.wait()
                proc.stdout.close()
                if bridge:
                    bridge.done.set()
                    bridge.shutdown()
                    bridge.server_close()
                if proc.returncode and proc.returncode > 0:
                    write(("Exit " + str(proc.returncode)).encode())
            if timed_out:
                return "timeout"
            return "error" if proc.returncode else "completed"
