@echo off
setlocal
pushd "%~dp0" || exit /b 1
set "rc=1"
python -I -c "import sys, venv, ensurepip; sys.exit(sys.version_info < (3,10))" >nul 2>nul
if not errorlevel 1 goto python
py -3 -I -c "import sys, venv, ensurepip; sys.exit(sys.version_info < (3,10))" >nul 2>nul
if errorlevel 1 goto missing
py -3 -I -B adapters\mcp_server\install.py
goto result
:python
python -I -B adapters\mcp_server\install.py
:result
set "rc=%errorlevel%"
goto done
:missing
echo Python 3.10+ with venv and ensurepip is required. See doc/MCP.md.
:done
popd
if not defined CI pause
exit /b %rc%
