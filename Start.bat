@echo off
setlocal
pushd "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
set "PATH=C:\msys64\ucrt64\bin;%PATH%"
call :python
:start
if not defined PY goto restart
%PY% -B source\server.py
if errorlevel 1 goto fail
popd
exit /b 0
:python
set "PY="
if exist "%LOCALAPPDATA%\Programs\Python\Python313\python.exe" (
  set "PATH=%LOCALAPPDATA%\Programs\Python\Python313;%PATH%"
)
py -3 -c "import sys,tkinter;assert sys.version_info >= (3,10)" >nul 2>nul
if not errorlevel 1 (
  set "PY=py -3"
  exit /b 0
)
python -c "import sys,tkinter;assert sys.version_info >= (3,10)" >nul 2>nul
if not errorlevel 1 set "PY=python"
exit /b 0
:restart
echo Python 3.10+ with Tcl/Tk is required. Reopen Install.bat after installation.
:fail
echo Setup or startup failed. See README.md.
pause
popd
exit /b 1
