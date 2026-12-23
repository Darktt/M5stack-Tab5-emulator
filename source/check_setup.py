"""Local dependency check. Does not install packages or change user files."""
import os, sys, shutil, tempfile, subprocess, pathlib
from http.server import ThreadingHTTPServer

def run(args, **options):
    subprocess.run(args, check=True, timeout=60, **options)

def check():
    print('Python:', sys.executable, sys.version.split()[0])
    if sys.version_info < (3, 10):
        raise RuntimeError('Python 3.10+ required')
    if sys.platform == 'darwin':
        if not os.path.isfile('/usr/bin/osascript'):
            raise RuntimeError('macOS file picker unavailable')
    else:
        import tkinter
        print('Tk:', tkinter.TkVersion)
    cpp = shutil.which(os.getenv('CXX',''))
    for name in (('g++','clang++') if os.name=='nt' else ('clang++','g++')):
        cpp = cpp or shutil.which(name)
    if not cpp:
        raise RuntimeError('No C++ compiler found')
    print('C++:',cpp)
    root = pathlib.Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory() as tmp:
        p = pathlib.Path(tmp)
        shutil.copy(root/'M5Unified.h',p)
        (p/'test.cpp').write_text('#include "M5Unified.h"\nint main(){delay(1);return M5.Display.width()!=1280;}\n',encoding='utf-8')
        exe = p/('check.exe' if os.name=='nt' else 'check')
        run([cpp,'-std=c++17','test.cpp','-o',exe.name],cwd=tmp)
        run([str(exe)],cwd=tmp)
        for name in ('M5.py','machine.py'):
            shutil.copy(root/name,p)
        (p/'pins').write_text('0 0 0 0 0 1 0 0 0 '+'-1 '*55,encoding='ascii')
        micro = shutil.which(os.getenv('MICROPYTHON','micropython'))
        print('Runtime:',micro or 'CPython compatibility mode')
        run([micro or sys.executable,'-c','import M5;from machine import Pin;M5.begin();assert M5.Imu.getAccel()[2]==1;assert Pin(53,Pin.IN).value()==0'],cwd=tmp)
    print('Tab5 dependency checks passed.')

if __name__ == '__main__':
    try:
        check()
    except Exception as exc:
        print('Setup check failed:',exc,file=sys.stderr)
        sys.exit(1)
