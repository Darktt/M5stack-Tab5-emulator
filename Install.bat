@echo off
setlocal
pushd "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
set "PATH=C:\msys64\ucrt64\bin;%PATH%"
call :python
if not defined PY (
  where winget >nul 2>nul || goto winget
  winget install -e --id Python.Python.3.13 --source winget --scope user
  if errorlevel 1 goto fail
  call :python
  if not defined PY goto restart
)
if defined CXX goto check
where g++ >nul 2>nul && goto check
where clang++ >nul 2>nul && goto check
if not exist "C:\msys64\usr\bin\bash.exe" (
  where winget >nul 2>nul || goto winget
  winget install -e --id MSYS2.MSYS2 --source winget
  if errorlevel 1 goto fail
)
if not exist "C:\msys64\usr\bin\bash.exe" (
  echo MSYS2 not found at C:\msys64. Add your UCRT64 bin folder to PATH.
  goto fail
)
set "MSYSTEM=UCRT64"
"C:\msys64\usr\bin\bash.exe" -lc "pacman -S --needed --noconfirm mingw-w64-ucrt-x86_64-gcc"
if errorlevel 1 goto fail
:check
%PY% -B source\check_setup.py
if errorlevel 1 goto fail
echo Ready. Double-click Start.bat to launch.
pause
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
:winget
echo Install App Installer from Microsoft Store for WinGet, then run Install.bat again.
goto fail
:restart
echo Python 3.10+ with Tcl/Tk is required. Reopen Install.bat after installation.
:fail
echo Setup or startup failed. See README.md.
pause
popd
exit /b 1
