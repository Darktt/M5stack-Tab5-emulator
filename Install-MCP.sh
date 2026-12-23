#!/bin/sh
set -eu
cd "$(dirname "$0")"
for py in python3.14 python3.13 python3.12 python3.11 python3.10 python3; do
    if command -v "$py" >/dev/null 2>&1 && "$py" -I -c 'import sys, venv, ensurepip; sys.exit(sys.version_info < (3,10))' 2>/dev/null; then
        exec "$py" -I -B adapters/mcp_server/install.py
    fi
done
echo 'Python 3.10+ with venv and ensurepip is required. See doc/MCP.md.' >&2
echo 'On Debian or Ubuntu install python3-venv for your Python version.' >&2
exit 1
