"""Only runs in the disposable Linux container. stdout carries bounded JSON lines."""

import base64
import json
import os
import re
import resource
import selectors
import socket
import subprocess
import sys
import time
from pathlib import Path


DISPLAY_PREFIXES = (b"@b ", b"@r ", b"@c ", b"@t ")
DISPLAY_RECORD_BYTES = 512
DISPLAY_RECORDS_PER_SECOND = 200
DISPLAY_RUN_RECORDS = 12000
DISPLAY_RUN_BYTES = 512 * 1024


def emit(kind, **data):
    print(json.dumps({"type": kind, **data}), flush=True)


def require(condition):
    if not condition:
        raise RuntimeError("isolation check failed")


def preflight():
    require(os.getuid() == os.getgid() == 65534 and set(os.getgroups()) <= {65534})
    status = dict(
        line.split(":", 1)
        for line in Path("/proc/self/status").read_text().splitlines()
    )
    require(
        all(int(status[k], 16) == 0 for k in ("CapEff", "CapPrm", "CapBnd", "CapAmb"))
    )
    require(int(status["NoNewPrivs"]) == 1 and int(status["Seccomp"]) == 2)
    # Some Linux kernels create tunnel interfaces even in an empty namespace.
    # Require every non-loopback interface to be administratively down (IFF_UP).
    interfaces = {name for _, name in socket.if_nameindex()}
    require("lo" in interfaces)
    require(
        all(
            not int((Path("/sys/class/net") / name / "flags").read_text(), 16) & 1
            for name in interfaces - {"lo"}
        )
    )
    for key, maximum in (
        (resource.RLIMIT_FSIZE, 16 * 1024**2),
        (resource.RLIMIT_NOFILE, 128),
        (resource.RLIMIT_CORE, 0),
    ):
        soft, hard = resource.getrlimit(key)
        require(0 <= soft <= hard <= maximum)
    require(os.statvfs("/").f_flag & os.ST_RDONLY)
    require(not Path("/var/run/docker.sock").exists())
    require(Path.cwd() == Path("/work"))
    work = os.statvfs("/work")
    require(0 < work.f_blocks * work.f_frsize <= 64 * 1024**2)
    require(
        any(
            fields[1:3] == ["/work", "tmpfs"]
            and {"rw", "nodev", "nosuid"} <= set(fields[3].split(","))
            for fields in map(str.split, Path("/proc/mounts").read_text().splitlines())
        )
    )
    cg = Path("/sys/fs/cgroup")
    require(0 < int((cg / "memory.max").read_text()) <= 512 * 1024**2)
    require(0 < int((cg / "pids.max").read_text()) <= 32)
    quota, period = map(int, (cg / "cpu.max").read_text().split())
    require(0 < quota <= period)
    require(
        len(Path("/proc/swaps").read_text().splitlines()) == 1
        or (cg / "memory.swap.max").read_text().strip() == "0"
    )
    for path in ("/usr/bin/g++", "/usr/bin/micropython"):
        require(os.access(path, os.X_OK))
    Path("pins").write_text("")
    emit("isolated")


def pins(text):
    Path(".pins").write_text(text, encoding="ascii")
    os.replace(".pins", "pins")


def execute(cmd, phase, seconds):
    # The source program has no command channel back to the host.
    budget = 65536 if phase == "compile" else 4194304
    deadline = time.monotonic() + seconds
    env = {
        "PATH": "/usr/bin:/bin",
        "TMPDIR": "/work",
        "HOME": "/work",
        "MICROPYPATH": "/opt/tab5",
        "LC_ALL": "C",
    }
    p = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=env,
    )
    output = bytearray()
    pending = bytearray()
    inputs = bytearray()
    levels = {}
    lines = 0
    display_second = display_rate = display_records = display_bytes = 0
    with selectors.DefaultSelector() as sel:
        sel.register(p.stdout, selectors.EVENT_READ)
        sel.register(sys.stdin, selectors.EVENT_READ)
        while True:
            if time.monotonic() >= deadline:
                emit("error", phase=phase, reason="timeout")
                return False
            for key, _ in sel.select(0.2):
                data = os.read(key.fd, 4096)
                if key.fileobj is sys.stdin:
                    if not data:
                        return False
                    inputs.extend(data)
                    while b"\n" in inputs:
                        line, _, inputs = inputs.partition(b"\n")
                        pins(line.decode("ascii"))
                    require(len(inputs) <= 2048)
                    continue
                if not data:
                    if p.wait(timeout=max(0.1, deadline - time.monotonic())) == 0:
                        return True
                    text = output.decode(errors="replace")
                    match = re.search(r"Tab5\.ino:(\d+):(\d+): (?:fatal )?error:", text)
                    py = re.findall(r'File "main\.py", line (\d+)', text)
                    emit(
                        "error",
                        phase=phase,
                        reason="failed",
                        line=int(match[1]) if match else int(py[-1]) if py else None,
                        column=int(match[2]) if match else None,
                    )
                    return False
                budget -= len(data)
                lines += data.count(b"\n")
                if budget < 0 or lines > 100000:
                    emit("error", phase=phase, reason="output_limit")
                    return False
                output.extend(data)
                if len(output) > 65536:
                    del output[:-65536]
                if phase == "run":
                    pending.extend(data)
                    records = pending.split(b"\n")
                    pending = records.pop()
                    if len(pending) > 4096:
                        pending = bytearray(b"!")
                    for record in records:
                        record = record.rstrip(b"\r")
                        if (
                            record.startswith(DISPLAY_PREFIXES)
                            and len(record) <= DISPLAY_RECORD_BYTES
                            and b"\r" not in record
                        ):
                            second = int(time.monotonic())
                            if second != display_second:
                                display_second, display_rate = second, 0
                            display_rate += 1
                            display_records += 1
                            display_bytes += len(record)
                            if (
                                display_rate > DISPLAY_RECORDS_PER_SECOND
                                or display_records > DISPLAY_RUN_RECORDS
                                or display_bytes > DISPLAY_RUN_BYTES
                            ):
                                emit("error", phase=phase, reason="output_limit")
                                return False
                            emit(
                                "display",
                                record=base64.b64encode(record).decode("ascii"),
                            )
                            continue
                        m = re.fullmatch(rb"@p ([0-9]{1,2}) ([01])", record)
                        if m and int(m[1]) < 55:
                            pin, value = int(m[1]), int(m[2])
                            if levels.get(pin) != value:
                                levels[pin] = value
                                emit("gpio", pin=pin, value=value)


def main():
    preflight()
    request = json.loads(sys.stdin.buffer.readline(650000))
    if request["action"] == "probe":
        emit("done")
        return
    code = request["code"]
    pins(request["pins"])
    if request["language"] == "cpp":
        Path("main.cpp").write_text(
            '#include <M5Unified.h>\n#line 1 "Tab5.ino"\n'
            + code
            + "\nint main(){setbuf(stdout,nullptr);setup();for(;;){loop();delay(1);}}",
            encoding="utf-8",
        )
        compile_cmd = [
            "/usr/bin/g++",
            "-std=c++17",
            "-I/opt/tab5",
            "main.cpp",
            "-o",
            "app",
        ]
        run_cmd = ["./app"]
    else:
        Path("main.py").write_text(code, encoding="utf-8")
        compile_cmd = [
            "/usr/bin/micropython",
            "-c",
            "compile(open('main.py').read(),'main.py','exec')",
        ]
        run_cmd = ["/usr/bin/micropython", "main.py"]
    if not execute(compile_cmd, "compile", 30):
        return
    if request["action"] == "settings":
        # Isolated Python mode excludes the script directory. Load only the
        # immutable helper from the image, never Python modules from /work.
        sys.path.insert(0, "/opt/tab5")
        from settings import replay

        try:
            replay(run_cmd, request["language"], lambda stage: emit("settings", stage=stage))
        except TimeoutError:
            emit("error", reason="timeout")
            return
        except (OSError, ValueError, subprocess.SubprocessError):
            emit("error", reason="failed")
            return
    elif request["action"] == "run":
        emit("started")
        if not execute(run_cmd, "run", 120):
            return
    emit("done")


if __name__ == "__main__":
    try:
        main()
    except (
        OSError,
        ValueError,
        TypeError,
        RuntimeError,
        KeyError,
        subprocess.SubprocessError,
    ):
        emit("error", phase="sandbox", reason="worker_failed")
