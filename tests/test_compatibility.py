"""Exercise the real HTTP server with a disposable project and no browser."""
import os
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
        for name in ('Tab5.html', 'server.py', 'M5Unified.h', 'M5.py', 'machine.py'):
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
