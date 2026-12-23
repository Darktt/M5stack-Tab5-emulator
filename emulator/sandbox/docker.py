"""Disposable, local Docker runs. No host mounts, arbitrary commands or client paths."""

import base64
import hashlib
import io
import json
import os
import queue
import re
import secrets
import shutil
import subprocess as sp
import tarfile
import tempfile
import threading
import time
from pathlib import Path

from emulator.sandbox.settings import STAGES

ROOT = Path(__file__).resolve().parents[2]
TAG = "tab5-sandbox:1"
LABEL = "io.tab5.sandbox.build"
POLICY = (
    "--rm",
    "--interactive",
    "--pull=never",
    "--network=none",
    "--ipc=none",
    "--cgroupns=private",
    "--read-only",
    "--user=65534:65534",
    "--cap-drop=ALL",
    "--security-opt=no-new-privileges",
    "--log-driver=none",
    "--cpus=1",
    "--memory=512m",
    "--memory-swap=512m",
    "--pids-limit=32",
    "--ulimit=nofile=128:128",
    "--ulimit=core=0",
    "--ulimit=fsize=16777216",
    "--tmpfs=/work:rw,exec,nosuid,nodev,size=64m,mode=700,uid=65534,gid=65534",
    "--workdir=/work",
    "--entrypoint=/usr/bin/python3",
)


class Unavailable(RuntimeError):
    pass


def context():
    # Only SDK files and the worker may enter the build context, never the project tree.
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w") as tar:
        for rel in (
            "emulator/sandbox/Dockerfile",
            "emulator/sandbox/worker.py",
            "emulator/sandbox/settings.py",
            "source/WebServer.h",
            "source/Preferences.h",
            "source/M5Unified.h",
            "source/M5.py",
            "source/machine.py",
        ):
            path = ROOT / rel
            if path.resolve() != path or not path.is_file():
                raise Unavailable("Missing sandbox build file")
            info = tarfile.TarInfo(path.name)
            data = path.read_bytes().replace(b"\r\n", b"\n")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return archive.getvalue()


class Docker:
    def __init__(self, build=False):
        cli = shutil.which("docker")
        if not cli:
            raise Unavailable("Install Docker with Linux containers first.")
        archive = context()
        digest = hashlib.sha256(archive).hexdigest()
        # Resolve the local endpoint once. An empty CLI config prevents proxy/credential injection.
        endpoint = (
            os.getenv("DOCKER_HOST")
            or sp.check_output(
                [cli, "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"],
                timeout=10,
                text=True,
            ).strip()
        )
        if not (endpoint.startswith(("unix:///", "npipe:////./pipe/"))):
            raise Unavailable("Only local Docker engines are supported.")
        self.config = tempfile.TemporaryDirectory(prefix="tab5-docker-")
        self.cli = [cli, "--config", self.config.name, "--host", endpoint]
        self.env = {
            k: v
            for k, v in os.environ.items()
            if k.upper()
            in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "LANG")
        }
        try:
            if build:
                sp.run(
                    [
                        *self.cli,
                        "build",
                        "--pull",
                        "--label",
                        LABEL + "=" + digest,
                        "--tag",
                        TAG,
                        "-",
                    ],
                    input=archive,
                    check=True,
                    env=self.env,
                    timeout=600,
                )
            inspected = json.loads(
                sp.check_output(
                    [*self.cli, "image", "inspect", TAG], env=self.env, timeout=15
                )
            )[0]
            cfg = inspected["Config"]
            self.image = inspected["Id"]
            if (
                inspected["Os"] != "linux"
                or cfg.get("Volumes")
                or (cfg.get("Labels") or {}).get(LABEL) != digest
                or not re.fullmatch("sha256:[a-f0-9]{64}", self.image)
            ):
                raise Unavailable("Sandbox image mismatch. Rebuild the Tab5 image.")
            job = Job(self)
            if job.execute({"action": "probe"}, lambda _: None)["type"] != "done":
                raise Unavailable("The Docker sandbox failed its isolation checks.")
        except BaseException:
            self.close()
            raise

    def close(self):
        self.config.cleanup()


class Job:
    def __init__(self, backend):
        self.backend = backend
        self.name = "tab5-" + secrets.token_hex(16)
        self.cancel = threading.Event()
        self.inputs = queue.Queue(maxsize=64)

    def _cleanup(self, proc):
        if proc.poll() is None:
            try:
                sp.run(
                    [*self.backend.cli, "rm", "-f", self.name],
                    check=False,
                    env=self.backend.env,
                    stdout=sp.DEVNULL,
                    stderr=sp.DEVNULL,
                    timeout=6,
                )
            except (sp.SubprocessError, OSError):
                pass
            if proc.poll() is None:
                proc.kill()
            proc.wait()

    def execute(self, request, notify):
        docker = self.backend
        cmd = [
            *docker.cli,
            "run",
            "--name",
            self.name,
            *POLICY,
            docker.image,
            "-I",
            "-B",
            "-u",
            "/opt/tab5/worker.py",
        ]
        proc = sp.Popen(
            cmd, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.DEVNULL, env=docker.env
        )
        messages = queue.Queue(maxsize=256)

        def reader():
            try:
                while raw := proc.stdout.readline(1025):
                    if len(raw) > 1024:
                        break
                    messages.put_nowait(raw)
            except (OSError, ValueError, queue.Full):
                self.cancel.set()
            finally:
                try:
                    messages.put_nowait(None)
                except queue.Full:
                    self.cancel.set()

        def sender():
            try:
                proc.stdin.write(
                    json.dumps(request, ensure_ascii=False).encode() + b"\n"
                )
                proc.stdin.flush()
                while not self.cancel.is_set():
                    try:
                        line = self.inputs.get(timeout=0.1)
                    except queue.Empty:
                        continue
                    proc.stdin.write(line.encode("ascii") + b"\n")
                    proc.stdin.flush()
            except (OSError, ValueError):
                pass

        reader_thread = threading.Thread(target=reader, daemon=True)
        writer = threading.Thread(target=sender, daemon=True)
        reader_thread.start()
        phase = "sandbox"
        settings_stage = 0
        deadline = time.monotonic() + 25
        records = []
        display_count = display_bytes = 0
        # Allow transport bursts that span two worker clock buckets while
        # independently bounding the sustained render rate on the host.
        display_tokens = 400.0
        display_time = time.monotonic()
        next_frame = 0

        def publish_display():
            nonlocal next_frame
            if records:
                notify({"type": "display", "records": tuple(records)})
                records.clear()
                next_frame = time.monotonic() + 0.1

        try:
            while not self.cancel.is_set():
                if time.monotonic() >= next_frame:
                    publish_display()
                if time.monotonic() > deadline:
                    return {"type": "error", "phase": phase, "reason": "timeout"}
                try:
                    raw = messages.get(timeout=0.05)
                except queue.Empty:
                    continue
                if raw is None:
                    break
                msg = json.loads(raw)
                if not isinstance(msg, dict):
                    break
                kind = msg.get("type")
                if phase == "sandbox":
                    if msg != {"type": "isolated"}:
                        break
                    # Never send program bytes before this particular container passes.
                    writer.start()
                    phase = "compile"
                    deadline = time.monotonic() + 35
                elif (
                    kind == "started"
                    and phase == "compile"
                    and request["action"] == "run"
                ):
                    phase = "run"
                    deadline = time.monotonic() + 125
                    next_frame = time.monotonic() + 0.1
                    notify({"type": "started"})
                elif kind == "settings" and request["action"] == "settings":
                    if (
                        phase not in ("compile", "settings")
                        or settings_stage >= len(STAGES)
                        or msg.get("stage") != STAGES[settings_stage]
                    ):
                        break
                    if phase == "compile":
                        phase = "settings"
                        deadline = time.monotonic() + 45
                    notify({"type": "settings", "stage": STAGES[settings_stage]})
                    settings_stage += 1
                elif kind == "gpio" and phase == "run":
                    pin, value = msg.get("pin"), msg.get("value")
                    if (
                        type(pin) is not int
                        or not 0 <= pin <= 54
                        or type(value) is not int
                        or value not in (0, 1)
                    ):
                        break
                    notify({"type": "gpio", "pin": pin, "value": value})
                elif kind == "display" and phase == "run":
                    encoded = msg.get("record")
                    if not isinstance(encoded, str):
                        break
                    record = base64.b64decode(encoded, validate=True)
                    if not 0 < len(record) <= 512 or b"\n" in record or b"\r" in record:
                        break
                    display_count += 1
                    display_bytes += len(record)
                    now = time.monotonic()
                    display_tokens = min(
                        400.0, display_tokens + (now - display_time) * 200
                    ) - 1
                    display_time = now
                    if (
                        display_tokens < 0
                        or display_count > 12000
                        or display_bytes > 512 * 1024
                    ):
                        publish_display()
                        return {"type": "error", "phase": phase, "reason": "output_limit"}
                    records.append(record)
                elif kind == "done":
                    if request["action"] == "settings" and settings_stage != len(STAGES):
                        break
                    if phase == "compile" and request["action"] == "run":
                        break
                    if proc.wait(timeout=5) == 0:
                        publish_display()
                        return {"type": "done"}
                    break
                elif kind == "error":
                    reason = msg.get("reason")
                    if reason not in ("failed", "timeout", "output_limit"):
                        break
                    publish_display()
                    error = {"type": "error", "reason": reason, "phase": phase}
                    if phase == "settings":
                        error["stage"] = STAGES[settings_stage - 1]
                    for k in ("line", "column"):
                        if type(msg.get(k)) is int and 0 < msg[k] <= 100000:
                            error[k] = msg[k]
                    return error
                else:
                    break
        except (OSError, ValueError, sp.SubprocessError, RecursionError):
            pass
        finally:
            self.cancel.set()
            self._cleanup(proc)
            reader_thread.join(timeout=1)
            if writer.ident is not None:
                writer.join(timeout=1)
            proc.stdin.close()
            proc.stdout.close()
        return {"type": "error", "phase": "sandbox", "reason": "interrupted"}


if __name__ == "__main__":
    import sys

    try:
        backend = Docker(build=True)
        backend.close()
    except (Unavailable, OSError, sp.SubprocessError, KeyError, ValueError) as exc:
        sys.exit(f"Sandbox setup failed: {exc}")
    print(
        "Tab5 sandbox image ready. Start source/tab5_mcp.py --ai for an isolated test session."
    )
