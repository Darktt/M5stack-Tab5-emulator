"""Install only the optional stdio adapter, leaving system Python and client files alone."""

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VENV = ROOT / ".venv-mcp"
PYTHON = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
REQUIREMENTS = Path(__file__).with_name("requirements.txt")


def run(*args, timeout=300):
    subprocess.run(args, cwd=ROOT, check=True, timeout=timeout)


def install():
    if sys.version_info < (3, 10):  # noqa: UP036 - installer also runs before project setup
        raise RuntimeError("Python 3.10+ required. Install Python and retry.")
    if VENV.is_symlink() or VENV.resolve() != VENV:
        raise RuntimeError("Expected a local .venv-mcp directory, not a link.")
    if not VENV.exists():
        print("Creating .venv-mcp ...", flush=True)
        run(sys.executable, "-I", "-m", "venv", "--without-pip", VENV)
    if not (VENV / "pyvenv.cfg").is_file() or not PYTHON.is_file():
        raise RuntimeError(
            "Invalid .venv-mcp. Move the existing directory aside and retry."
        )
    run(
        PYTHON,
        "-I",
        "-c",
        "import sys,pathlib;sys.exit(0 if sys.version_info >= (3,10) and sys.prefix!=sys.base_prefix and pathlib.Path(sys.prefix).resolve()==pathlib.Path(sys.argv[1]) else 1)",
        VENV,
    )
    if subprocess.run(
        [PYTHON, "-I", "-m", "pip", "--version"],
        check=False,
        stderr=subprocess.DEVNULL,
        timeout=30,
    ).returncode:
        run(PYTHON, "-I", "-m", "ensurepip", "--upgrade")
    pip = [
        PYTHON,
        "-I",
        "-m",
        "pip",
        "--isolated",
        "--require-virtualenv",
        "--disable-pip-version-check",
        "--no-input",
    ]
    run(*pip, "install", "-r", REQUIREMENTS)
    run(*pip, "check")
    print("Testing MCP over stdio with a temporary device ...", flush=True)
    run(
        PYTHON,
        "-B",
        "-m",
        "unittest",
        "adapters.mcp_server.tests.test_stdio.StdioTests.test_catalog",
        timeout=60,
    )
    print("MCP ready. Launch configuration (no access to your editor):")
    print(
        json.dumps(
            {
                "mcpServers": {
                    "tab5": {
                        "command": str(PYTHON),
                        "args": ["-B", str(ROOT / "source" / "tab5_mcp.py")],
                    }
                }
            },
            indent=2,
        )
    )
    print("For read-only Attach, see doc/MCP.md.")


if __name__ == "__main__":
    try:
        install()
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        print("MCP installation failed:", exc, file=sys.stderr)
        print(
            "Check Python 3.10+, venv, ensurepip and network access. See doc/MCP.md.",
            file=sys.stderr,
        )
        sys.exit(1)
