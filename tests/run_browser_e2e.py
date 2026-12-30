"""Run the existing Playwright suite in a local, network-isolated Linux container."""

import argparse
import io
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tarfile
import tempfile


ROOT = Path(__file__).resolve().parents[1]
IMAGE = "tab5-browser-e2e:1"
# No checkout mount, credentials, drafts, application data or Git metadata.
FILES = (
    "tests/test_device_review_e2e.py", "tests/device_review_e2e.mjs",
    "tests/browser_review.py", "tests/device_replay.py", "tests/deployment_peer.py",
    "source/DeviceReview.html", "source/M5Unified.h", "source/M5.py", "source/machine.py",
    "examples/UsbReplay/UsbReplay.ino", "examples/UsbReplay/main.py",
    "emulator/__init__.py", "emulator/core/__init__.py", "emulator/core/http.py",
    "emulator/core/state.py",
    *(f"emulator/devices/{name}.py" for name in (
        "__init__", "_protocol", "comparison", "confirmation", "deployment",
        "operation_prompt", "serial_monitor", "usb_serial", "wifi",
    )),
)


def sources():
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w") as archive:
        for name in FILES:
            path = ROOT / name
            if path.resolve() != path or not path.is_file():
                raise ValueError(f"Expected a regular project file: {name}")
            archive.add(path, arcname=name, recursive=False)
    return data.getvalue()


def build():
    # The build receives only the dependency recipe. Send current sources at runtime.
    with tempfile.TemporaryDirectory() as config:
        env = dict(os.environ, BUILDX_CONFIG=config)
        subprocess.run(["docker", "build", "-t", IMAGE, "-"], check=True, env=env,
                       input=(ROOT / "tests/browser-e2e.Dockerfile").read_bytes())


def check_removed(name):
    remaining = subprocess.run(
        ["docker", "ps", "-aq", "--filter", f"name=^/{name}$"],
        capture_output=True, timeout=15, check=True,
    )
    if remaining.stdout.strip():
        raise RuntimeError("Browser test container cleanup failed")


def run_container(command, name, timeout, *, output=None):
    archive = sources()
    try:
        status = subprocess.run(command, input=archive, timeout=timeout,
                                stdout=output, stderr=output).returncode
    except subprocess.TimeoutExpired:
        print("Browser container timed out", file=output or sys.stderr)
        status = 124
    finally:
        # --rm normally removes it first. Check the exact name even after client timeout.
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=15)
        check_removed(name)
    return status


def require_local_docker():
    host = os.environ.get("DOCKER_HOST")
    if not host or os.environ.get("DOCKER_CONTEXT"):
        host = subprocess.check_output(["docker", "context", "inspect", "--format",
                                       "{{.Endpoints.docker.Host}}"], text=True).strip()
    if not host.startswith(("unix://", "npipe://")):
        raise ValueError("Select a local Docker context")


def browser_command(name, *, smoke, verbose):
    command = [
        "docker", "run", "--rm", "--init", "--pull=never", "-i", "--name", name,
        "--network=none", "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
        "--pids-limit=256", "--memory=2g", "--shm-size=256m",
        "--tmpfs=/work:rw,noexec,nosuid,nodev,size=16m,mode=1777",
        "--tmpfs=/tmp:rw,exec,nosuid,nodev,size=512m,mode=1777",
        "-e", "TAB5_E2E_VERBOSE=" + ("1" if verbose else "0"),
        IMAGE, "sh", "-ec",
        'tar -xf -; uname -m; python3 --version; node --version; '
        'node -p "require(\'playwright/package.json\').version"; '
        'micropython -c "import sys; print(sys.version)"; '
        'exec python3 -B -m tests.test_device_review_e2e "$@"', "review",
    ]
    if smoke:
        command.append("--smoke")
    return command


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", action="store_true", help="Build dependencies before testing")
    parser.add_argument("--smoke", action="store_true", help="Run only Arduino C++ over USB Serial")
    parser.add_argument("--verbose", action="store_true", help="Print each browser step")
    args = parser.parse_args()
    try:
        require_local_docker()
    except ValueError as error:
        parser.error(str(error))
    if args.build:
        build()
    name = "tab5-review-" + secrets.token_hex(8)
    command = browser_command(name, smoke=args.smoke, verbose=args.verbose)
    return run_container(command, name, 210 if args.smoke else 700)


if __name__ == "__main__":
    raise SystemExit(main())
