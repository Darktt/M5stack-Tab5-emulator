"""Exercise the real HTTP server with a disposable project and no browser."""
import json
import os
from urllib.parse import urlencode
from urllib.error import HTTPError
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from urllib.request import Request, build_opener, ProxyHandler

ROOT = Path(__file__).resolve().parents[1]


class Compatibility(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        shutil.copytree(ROOT / 'examples', Path(folder.name) / 'examples')
        for name in ('app_web.py', 'WebServer.h', 'Preferences.h', 'Tab5.html', 'server.py', 'M5Unified.h', 'M5.py', 'machine.py'):
            shutil.copy(ROOT / name, folder.name)
        server = subprocess.Popen(
            [sys.executable, '-B', 'server.py'], cwd=folder.name,
            env=dict(os.environ, TEST_ONLY='1', PYTHONUTF8='1'),
            stdout=subprocess.PIPE, text=True, encoding='utf-8',
        )
        cls.addClassCleanup(server.stdout.close)
        cls.addClassCleanup(server.wait, timeout=10)
        cls.addClassCleanup(server.terminate)
        cls.url = next(line.strip() for line in server.stdout if line.startswith('http://127.0.0.1:'))
        cls.client = build_opener(ProxyHandler({}))
        with cls.client.open(cls.url, timeout=10) as page:
            html = page.read().decode()
        cls.key = re.search(r"const key='([a-f0-9]{64})'", html)[1]
        runtime = os.getenv('MICROPYTHON', 'micropython')
        expected = 'MicroPython' if shutil.which(runtime) else 'CPython'
        if f"local&&'{expected}'==='CPython'" not in html:
            raise AssertionError('Incorrect runtime in served page')

    def execute(self, language, code):
        pins = [0] * 55
        pins[53] = 1
        state = [1, 325, 190, 0.5, -0.25, 1, 10, 20, -30, *pins]
        req = Request(self.url + '/' + language, code.encode(), headers={
            'Origin': self.url, 'X-Key': self.key, 'X-Pins': ' '.join(map(str, state)),
        })
        with self.client.open(req, timeout=45) as response:
            result = response.read().decode(errors='replace').splitlines()
        self.assertEqual(result, ['@ready', '@c 325 190 40 65535', '@p 54 1'])

    def test_cpp(self):
        self.execute('cpp', """
#include <M5Unified.h>
void setup() {
  M5.begin();
  pinMode(53, INPUT);
  pinMode(54, OUTPUT);
}
void loop() {
  M5.update();
  auto t = M5.Touch.getDetail();
  float x, y, z, gx, gy, gz;
  M5.Imu.getAccel(&x, &y, &z);
  M5.Imu.getGyro(&gx, &gy, &gz);
  if (t.isPressed() && x == 0.5f && gz == -30)
    M5.Display.fillCircle(t.x, t.y, 40, 65535);
  digitalWrite(54, digitalRead(53));
  std::exit(0);
}
""")

    def test_python(self):
        self.execute('py', """
import M5
from machine import Pin
M5.begin()
M5.update()
assert M5.Touch.getCount() == 1
assert M5.Imu.getAccel()[0] == 0.5
assert M5.Imu.getGyro()[2] == -30
M5.Lcd.fillCircle(M5.Touch.getX(), M5.Touch.getY(), 40, 65535)
Pin(54, Pin.OUT).value(Pin(53, Pin.IN).value())
""")

    def test_app_settings(self):
        headers = {'Origin': self.url, 'X-Key': self.key}
        for lang in ('cpp', 'py'):
            with self.client.open(self.url + '/examples/' + lang, timeout=5) as r:
                sample = r.read()
            for app_id, expected in [('weather', False), ('weather', True), ('other', False)]:
                with self.subTest(lang=lang, app_id=app_id, restored=expected):
                    code = sample.replace(b'tab5-app: weather', b'tab5-app: ' + app_id.encode())
                    req = Request(self.url + '/' + lang, code, headers)
                    with self.client.open(req, timeout=45) as run:
                        try:
                            log = []
                            for raw in run:
                                if raw.startswith(b'@app-url '):
                                    addr = 'http://127.0.0.1:%d' % int(raw.split()[1])
                                    break
                                log.append(raw)
                            else:
                                self.fail(repr(log))
                            with self.client.open(addr + '/api/status', timeout=8) as r:
                                self.assertEqual(json.load(r), dict(configured=expected, mins=23 if expected else 10))
                            data = urlencode(dict(key='' if expected else 'fake-+&=測試', mins=23)).encode()
                            with self.client.open(addr + '/save', data, timeout=8) as r:
                                self.assertEqual(r.status, 200)
                            with self.client.open(addr + '/', timeout=8) as r:
                                page = r.read().decode()
                                self.assertIn('已設定金鑰', page)
                                self.assertIn('value="23"', page)
                                self.assertNotIn('fake-', page)
                            with self.assertRaises(HTTPError) as error:
                                self.client.open(addr + '/save', b'mins=99', timeout=8)
                            error.exception.close()
                            self.assertEqual(error.exception.code, 400)
                        finally:
                            with self.client.open(Request(self.url + '/stop', b'', headers), timeout=5):
                                pass
