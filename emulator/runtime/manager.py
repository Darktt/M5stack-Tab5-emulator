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
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path

from emulator.core.events import Events
from emulator.core.state import DEFAULT_INPUT, HardwareState, valid
from emulator.core.workspace import Workspace
from emulator.runtime.limits import Limits, command, terminate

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
    def __init__(self, root, *, mode="personal", limits=None):
        self.workspace = Workspace(root, mode)
        self.limits = limits or Limits()
        self.closed = False
        self.active = 0
        self.process = None
        self.root = root
        self.lock = threading.RLock()
        self.done = threading.Condition(self.lock)
        self.job = None
        self.app_active = False
        self.generation = 0
        self.state = HardwareState()
        self.events = Events(self.lock, self.state)
        self.events.publish("device.started", "core")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        with self.done:
            self.closed = True
            self.stop()
            self.done.wait_for(lambda: not self.active)
        self.workspace.close()

    def _kill(self):
        if self.process:
            terminate(self.process)
            self.process = None
        self.job = None

    @contextmanager
    def _child(self, current, cmd, folder, env, *, compile_step=False):
        seconds = (
            self.limits.compile_seconds if compile_step else self.limits.run_seconds
        )
        expired = threading.Event()
        with self.lock:
            if current != self.generation or self.closed:
                raise InterruptedError("Run cancelled")
            if not compile_step:
                (folder / "pins").write_text(self.state.last_input, encoding="ascii")
            proc = sp.Popen(
                command(cmd, self.workspace.mode == "temporary", compile_step),
                cwd=folder,
                env=env,
                stdout=sp.PIPE,
                stderr=sp.STDOUT,
                start_new_session=not windows,
                stdin=sp.DEVNULL,
            )
            self.process = proc
            if not compile_step:
                self.job = (proc, folder)
                self.state.started()
                self.events.publish(
                    "runtime.started", "runtime", language=self.state.language
                )

        def expire():
            with self.lock:
                if self.process is proc:
                    expired.set()
                    self._kill()

        timer = threading.Timer(seconds, expire)
        timer.start()
        try:
            yield proc, expired
        finally:
            timer.cancel()
            with self.lock:
                if self.process is proc:
                    self._kill()
            proc.wait()
            proc.stdout.close()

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
            state = self.state.snapshot(bool(compiler), bool(micro))
            state["capabilities"].update(
                workspace=self.workspace.mode, limits=asdict(self.limits), sandbox=False
            )
            return {
                **state,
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
            if self.closed or self.workspace.mode == "automation":
                raise PermissionError("Read-only workspace")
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
        if self.workspace.mode == "automation":
            raise PermissionError("Automatic execution requires an OS sandbox")
        if len(code.encode()) > self.limits.source_bytes:
            raise ValueError("Program too large")
        if language not in ("cpp", "py"):
            raise ValueError("unsupported language")
        if not valid(initial):
            initial = DEFAULT_INPUT
        with self.lock:
            if self.closed:
                raise PermissionError("Workspace closed")
            self._end("replaced")
            self.active += 1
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
                self.active -= 1
                self.done.notify_all()
                if current == self.generation:
                    if reason in (
                        "failed",
                        "error",
                        "timeout",
                        "compile_timeout",
                        "output_limit",
                        "compiler_output_limit",
                    ):
                        kind = (
                            "compiler.error"
                            if reason
                            in ("failed", "compile_timeout", "compiler_output_limit")
                            and language == "cpp"
                            else "runtime.error"
                        )
                        self.events.publish(kind, "runtime", reason=reason)
                    self._end(reason)

    def _execute(self, current, language, code, initial, write):
        source = self.root / "source"
        with tempfile.TemporaryDirectory(dir=self.workspace.work_dir) as d:
            p = Path(d)
            for f in ["M5Unified.h", "machine.py", "M5.py"]:
                shutil.copy(source / f, p)
            env = self.workspace.environment()
            marker = re.match(
                r"\s*(?://|#)\s*tab5-app:\s*([A-Za-z0-9_-]{1,48})[ \t]*\r?$",
                code,
                re.MULTILINE,
            )
            app_id = (
                marker[1] if marker else hashlib.sha256(code.encode()).hexdigest()[:24]
            )
            if marker or "Preferences.h" in code or "TAB5_APP_DIR" in code:
                try:
                    data_dir = self.workspace.app_folder(language, app_id)
                except OSError:
                    write("無法建立應用程式資料夾".encode())
                    return "failed"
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
                    if (source / filename).is_file():
                        shutil.copy(source / filename, p)
                if not compiler:
                    write(
                        "找不到 C++17 編譯器。請安裝 g++ 或 clang++ 並加入 PATH。".encode()
                    )
                    return "failed"
                exe = "app.exe" if windows else "app"
                (p / "main.cpp").write_text(
                    '#include <M5Unified.h>\n#line 1 "Tab5.ino"\n'
                    + code
                    + "\nint main(){setbuf(stdout,nullptr);setup();for(;;){loop();delay(1);}}",
                    encoding="utf-8",
                )
                try:
                    compile_cmd = [compiler, "-std=c++17", "-I.", "main.cpp", "-o", exe]
                    with self._child(
                        current,
                        compile_cmd,
                        p,
                        dict(self.workspace.environment(), LC_ALL="C"),
                        compile_step=True,
                    ) as (cc, expired):
                        diagnostics = cc.stdout.read(self.limits.compiler_bytes + 1)
                        if len(diagnostics) <= self.limits.compiler_bytes:
                            cc.wait()
                    if expired.is_set():
                        write("編譯超時，已停止。".encode())
                        return "compile_timeout"
                    if len(diagnostics) > self.limits.compiler_bytes:
                        write(diagnostics[:8000] + "\n編譯輸出超過上限。".encode())
                        return "compiler_output_limit"
                    if cc.returncode:
                        write(diagnostics[:8000])
                        return "failed"
                except OSError as e:
                    write(str(e).encode())
                    return "failed"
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
            limit_hit = False
            try:
                with self._child(current, cmd, p, env) as (proc, expired):
                    write(b"@ready\n")
                    total = 0
                    for i, line in enumerate(
                        iter(lambda: proc.stdout.readline(4096), b"")
                    ):
                        total += len(line)
                        if (
                            i >= self.limits.output_lines
                            or total > self.limits.output_bytes
                        ):
                            limit_hit = True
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
                                from source.app_web import start_bridge

                                bridge = start_bridge(p)
                                web_port = bridge.server_port
                            with self.lock:
                                if current == self.generation and not self.app_active:
                                    self.app_active = True
                                    self.events.publish("app_web.started", "runtime")
                            line = f"@app-url {web_port}\n".encode()
                        write(line.replace(b"\r\n", b"\n"))
                    if not limit_hit:
                        proc.wait()
            except OSError as e:
                if current == self.generation:
                    try:
                        write(str(e).encode())
                    except OSError:
                        pass
                return "error"
            finally:
                if bridge:
                    bridge.done.set()
                    bridge.shutdown()
                    bridge.server_close()
            if expired.is_set() or limit_hit:
                message = "程式輸出超過上限" if limit_hit else "執行超時"
                write(("\n" + message + "，已停止。\nExit 1").encode())
                return "output_limit" if limit_hit else "timeout"
            if proc.returncode and current == self.generation:
                write(("Exit " + str(abs(proc.returncode))).encode())
            return "error" if proc.returncode else "completed"
