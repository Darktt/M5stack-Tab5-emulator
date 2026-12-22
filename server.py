from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import base64,json,sys,time,re,socket
import subprocess as sp, tempfile, secrets, threading, shutil, os, signal, webbrowser
from pathlib import Path
root=Path(__file__).resolve().parent
windows=os.name=='nt'
compiler=shutil.which(os.environ.get('CXX','')) or next((shutil.which(c) for c in (('g++','clang++') if windows else ('clang++','g++')) if shutil.which(c)),None)
micro=shutil.which(os.environ.get('MICROPYTHON','micropython'))
draft=root/".tab5-drafts.json"
versions={}
token=secrets.token_hex(32)
lock=threading.Lock()
job=None
generation=0
def kill():
 global job
 if job:
  try: job[0].kill()
  except ProcessLookupError: pass
  job=None
def valid(data):
 try:
  v=data.split()
  return len(v)==64 and v[0] in ('0','1') and 0<=int(v[1])<1280 and 0<=int(v[2])<720 and all(abs(float(x))<=2000 for x in v[3:9]) and all(x in ('0','1','-1') for x in v[9:])
 except ValueError:return False
import hashlib
file_lock=threading.Lock()
files={}
def choose_file(action,name):
 if sys.platform!='darwin':
  dialog="import tkinter as tk,sys,json\nfrom tkinter import filedialog\nw=tk.Tk()\nw.withdraw()\nw.attributes('-topmost',True)\nif sys.argv[1]=='open':\n path=filedialog.askopenfilename(parent=w,title='Tab5',filetypes=[('Tab5','*.ino *.py'),('All','*')])\nelse:\n name=sys.argv[2]\n path=filedialog.asksaveasfilename(parent=w,title='Tab5',initialfile=name,defaultextension='.'+name.split('.')[-1])\nw.destroy()\nprint(json.dumps(path or ''))\n"
  r=sp.run([sys.executable,'-I','-c',dialog,action,name],capture_output=True)
  if r.returncode:raise ValueError('選檔需要桌面環境與 Python Tk。請安裝 tkinter，或使用支援直接選檔的瀏覽器。')
  return json.loads(r.stdout)
 script='on run argv\n  activate\n  try\n    if (item 1 of argv) is "open" then\n      set picked to choose file with prompt "Tab5 — 開啟 .ino 或 .py 程式"\n    else\n      set picked to choose file name with prompt "Tab5 — 儲存程式（請保留副檔名）" default name (item 2 of argv)\n    end if\n    return POSIX path of picked\n  on error number -128\n    return ""\n  end try\nend run\n'
 r=sp.run(['/usr/bin/osascript','-',action,name],input=script,text=True,capture_output=True)
 if r.returncode:raise ValueError('無法開啟 macOS 檔案對話框，請檢查終端機權限。')
 return r.stdout.removesuffix('\n')
def contents(p):
 if p.is_symlink() or not p.is_file() or p.stat().st_size>100000:
  raise ValueError('請選擇 100 KB 以內的普通檔案。')
 return p.read_bytes()
def digest(data):return hashlib.sha256(data).hexdigest()
def file_op(action,x):
 if not isinstance(x,dict):raise ValueError('請求格式錯誤')
 h=x.get('handle')
 if action=='save' and h:
  if h not in files:raise ValueError('檔案連結已失效，請另存新檔。')
  p,expected=files[h]
 else:
  proposed=Path(x.get('name','')).name
  chosen=choose_file(action,proposed)
  if not chosen:return {'cancel':True}
  p=Path(chosen)
  if not p.is_absolute() or p.is_symlink() or p.suffix.lower() not in ('.ino','.py'):
   raise ValueError('請選擇 .ino 或 .py 檔案，並保留副檔名。')
  h=secrets.token_hex(24)
  expected=None
 if p.parent.resolve()==root and p.name.lower() in ('server.py','machine.py','m5.py'):
  raise ValueError('請勿選擇模擬器本身的程式檔。')
 if action=='open':
  data=contents(p)
  try:source=data.decode('utf-8-sig')
  except UnicodeError:raise ValueError('請使用 UTF-8 編碼。')
 else:
  if p.suffix.lower()!=x['ext']:raise ValueError('請保留原程式語言的副檔名。')
  data=x['source'].encode()
  if len(data)>100000:raise ValueError('程式超過 100 KB，無法儲存。')
  if expected:
   current=digest(contents(p)) if p.exists() else 'missing'
   if current!=expected and current!=x.get('confirmed'):return {'conflict':current}
  tmp=None
  try:
   with tempfile.NamedTemporaryFile(dir=p.parent,delete=False) as f:
    tmp=Path(f.name);f.write(data);f.flush();os.fsync(f.fileno())
   if p.exists():shutil.copymode(p,tmp)
   os.replace(tmp,p)
  finally:
   if tmp:tmp.unlink(missing_ok=True)
 files[h]=(p,digest(data))
 result={'name':p.name,'handle':h}
 if action=='open':result['source']=source
 return result
class Handler(BaseHTTPRequestHandler):
 def log_message(self,*a): pass
 def headers_for(self,mime='text/plain'):
  self.send_response(200)
  self.send_header('Content-Type',mime+'; charset=utf-8')
  self.send_header('Cache-Control','no-store')
  self.send_header('X-Frame-Options','DENY')
  self.end_headers()
 def do_GET(self):
  if self.headers.get('Host')!=host:return self.send_error(404)
  if self.path in ('/examples/cpp','/examples/py'):
   filename='AppSettings.ino' if self.path.endswith('cpp') else 'main.py'
   self.headers_for()
   self.wfile.write((root/'examples'/'AppSettings'/filename).read_bytes())
   return
  if self.path!='/':return self.send_error(404)
  data=base64.b64encode(draft.read_bytes()) if draft.is_file() else b''
  self.headers_for('text/html')
  self.wfile.write((root/'Tab5.html').read_bytes().replace(b'__LOCAL_KEY__',token.encode()).replace(b'__DRAFT_DATA__',data).replace(b'__PY_ENGINE__',b'MicroPython' if micro else b'CPython'))
 def do_POST(self):
  global job,generation
  if self.headers.get('Host')!=host or self.headers.get('Origin')!=url or self.headers.get('X-Key')!=token:return self.send_error(403)
  n=int(self.headers.get('Content-Length',0))
  if self.path in ('/file/open','/file/save'):
   if not 0<n<=700000:return self.send_error(413)
   try:
    x=json.loads(self.rfile.read(n))
    with file_lock:result=file_op(self.path.split('/')[-1],x)
   except OSError:result={'error':'無法存取檔案，請確認資料夾權限及可用空間。'}
   except (ValueError,KeyError,TypeError,AttributeError) as e:result={'error':str(e)}
   self.headers_for('application/json')
   self.wfile.write(json.dumps(result).encode());return
  if self.path=='/draft':
   if not 0<n<=1500000:return self.send_error(413)
   raw=self.rfile.read(n)
   try:
    x=json.loads(raw)
    if not (x['index'] in (0,1) and all(isinstance(x[k],list) and len(x[k])==2 and all(isinstance(v,str) for v in x[k]) for k in ['names','code']) and isinstance(x['session'],str) and isinstance(x['rev'],int)):raise ValueError
    with lock:
     if x['rev']>versions.get(x['session'],-1):
      with tempfile.NamedTemporaryFile(dir=root,delete=False) as f:f.write(raw)
      os.replace(f.name,draft)
      versions[x['session']]=x['rev']
   except (KeyError,TypeError,ValueError):return self.send_error(400)
   except OSError:return self.send_error(500)
   self.headers_for();return
  if not 0<=n<=100000:return self.send_error(413)
  code=self.rfile.read(n).decode()
  self.headers_for()
  with lock:
   if self.path=='/pins':
    if job and valid(code):
     p=job[1]/'tmpinput';p.write_text(code,encoding='ascii')
     for retry in range(20):
      try:
       p.replace(job[1]/'pins');break
      except PermissionError:
       if retry==19:raise
       time.sleep(.003)
    return
   kill()
   generation+=1; current=generation
   if self.path not in ['/cpp','/py']:return
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)
   for f in ['M5Unified.h','machine.py','M5.py']:shutil.copy(root/f,p)
   env=os.environ.copy()
   marker=re.match(r'\s*(?://|#)\s*tab5-app:\s*([A-Za-z0-9_-]{1,48})[ \t]*\r?$',code,re.M)
   app_id=marker[1] if marker else hashlib.sha256(code.encode()).hexdigest()[:24]
   data_dir=root/'.tab5-apps'/self.path[1:]/('app-'+app_id)
   if marker or 'Preferences.h' in code or 'TAB5_APP_DIR' in code:
    try:data_dir.mkdir(parents=True,exist_ok=True,mode=0o700)
    except OSError:return self.wfile.write('無法建立應用程式資料夾'.encode())
    env['TAB5_APP_DIR']=str(data_dir)
   bridge=None
   if self.path=='/py':
    with socket.socket() as sock:
     sock.bind(('127.0.0.1',0))
     web_port=sock.getsockname()[1]
    env['TAB5_WEB_PORT']=str(web_port)
   initial=self.headers.get('X-Pins','0 0')
   (p/'pins').write_text(initial if valid(initial) else '0 0 0 0 0 1 0 0 0 '+'-1 '*55)
   if self.path=='/cpp':
    for filename in ('WebServer.h','Preferences.h'):
     if (root/filename).is_file():shutil.copy(root/filename,p)
    if not compiler:return self.wfile.write('找不到 C++17 編譯器。請安裝 g++ 或 clang++ 並加入 PATH。'.encode())
    exe='app.exe' if windows else 'app'
    (p/'main.cpp').write_text('#include <M5Unified.h>\n#line 1 "Tab5.ino"\n'+code+'\nint main(){setbuf(stdout,nullptr);setup();for(;;){loop();delay(1);}}',encoding='utf-8')
    try:
     r=sp.run([compiler,'-std=c++17','-I.','main.cpp','-o',exe],cwd=d,stdout=sp.PIPE,stderr=sp.STDOUT,timeout=30,env=dict(os.environ,LC_ALL='C'))
    except (sp.TimeoutExpired,OSError) as e:return self.wfile.write(str(e).encode())
    if r.returncode:return self.wfile.write(r.stdout[:8000])
    cmd=[str(p/exe)]
   else:
    (p/'main.py').write_text(code,encoding='utf-8')
    if micro:cmd=[micro,'main.py']
    else:
     (p/'compat.py').write_text('import time,runpy\nstart=time.monotonic()\ntime.sleep_ms=lambda ms:time.sleep(ms/1000)\ntime.ticks_ms=lambda:int((time.monotonic()-start)*1000)\ntime.ticks_diff=lambda a,b:a-b\nrunpy.run_path("main.py",run_name="__main__")\n',encoding='utf-8')
     cmd=[sys.executable,'-X','utf8','-u','compat.py']
   with lock:
    if current!=generation:return
    kill()
    try:proc=sp.Popen(cmd,cwd=d,env=env,stdout=sp.PIPE,stderr=sp.STDOUT,start_new_session=not windows,stdin=sp.DEVNULL)
    except OSError as e:return self.wfile.write(str(e).encode())
    job=(proc,p)
   def finish():
    with lock:
     if job and job[0] is proc:kill()
   timer=threading.Timer(120,finish);timer.start()
   try:
    self.wfile.write(b'@ready\n')
    for i,line in enumerate(iter(lambda:proc.stdout.readline(4096),b'')):
     if i>=100000:break
     if line.strip()==b'@web':
      if self.path=='/cpp' and not bridge:
       from app_web import start_bridge
       bridge=start_bridge(p)
       web_port=bridge.server_port
      line=('@app-url %d\n'%web_port).encode()
     self.wfile.write(line.replace(b'\r\n',b'\n'))
   except OSError:pass
   finally:
    timer.cancel();finish();proc.wait()
    if bridge:
     bridge.done.set()
     bridge.shutdown()
     bridge.server_close()
    if proc.returncode and proc.returncode>0:self.wfile.write(('Exit '+str(proc.returncode)).encode())
srv=ThreadingHTTPServer(('127.0.0.1',0),Handler)
host='127.0.0.1:'+str(srv.server_port)
url='http://'+host
print('C++:',compiler or 'not found')
print('Python:',micro or 'CPython compatibility mode')
print(url,flush=True)
if not os.getenv('TEST_ONLY'):webbrowser.open(url)
try:srv.serve_forever()
except KeyboardInterrupt:pass
finally:kill()
