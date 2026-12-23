"""Budgets for interactive runs. AI containers enforce separate limits in emulator.sandbox."""

import os
import signal
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Limits:
    source_bytes: int = 100_000
    compile_seconds: float = 30
    run_seconds: float = 120
    compiler_bytes: int = 64 * 1024
    output_bytes: int = 4 * 1024 * 1024
    output_lines: int = 100_000


def command(cmd, temporary, compile_step):
    if temporary and os.name == "posix":
        # Apply limits after spawning a fresh interpreter, never from a threaded preexec_fn.
        return [
            sys.executable,
            "-I",
            "-B",
            str(Path(__file__).resolve()),
            "compile" if compile_step else "run",
            *cmd,
        ]
    return cmd


def terminate(proc):
    if os.name == "posix":
        try:
            os.killpg(proc.pid, signal.SIGKILL)
            return
        except ProcessLookupError:
            return
        except PermissionError:
            pass
    elif os.name == "nt" and proc.poll() is None:
        try:
            taskkill = Path(os.environ["SystemRoot"]) / "System32" / "taskkill.exe"
            subprocess.run(
                [str(taskkill), "/PID", str(proc.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
                check=False,
            )
        except (KeyError, OSError, subprocess.TimeoutExpired):
            pass
    if proc.poll() is None:
        proc.kill()


if __name__ == "__main__":
    import resource

    compiling = sys.argv[1] == "compile"
    bounds = {
        resource.RLIMIT_CPU: 30 if compiling else 120,
        resource.RLIMIT_FSIZE: 16 * 1024 * 1024,
        resource.RLIMIT_CORE: 0,
    }
    if sys.platform.startswith("linux"):
        bounds[resource.RLIMIT_AS] = (1024 if compiling else 512) * 1024 * 1024
    for kind, limit in bounds.items():
        soft, hard = resource.getrlimit(kind)
        bound = min([limit] + [n for n in (soft, hard) if n != resource.RLIM_INFINITY])
        resource.setrlimit(kind, (bound, bound))
    os.execv(sys.argv[2], sys.argv[2:])
