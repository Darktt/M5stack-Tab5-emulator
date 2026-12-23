import time
import M5
from machine import Pin

source = Pin(53, Pin.IN)
mirror = Pin(54, Pin.OUT)
ax, ay, az, gx, gy, gz = [Pin(n, Pin.OUT) for n in range(46, 52)]

while True:
    M5.update()
    x, y, z = M5.Imu.getAccel()
    rx, ry, rz = M5.Imu.getGyro()
    mirror.value(source.value())
    ax.value(x > 0.5)
    ay.value(y < -0.5)
    az.value(z > 1.5)
    gx.value(rx < -20)
    gy.value(ry > 20)
    gz.value(rz < -20)
    time.sleep_ms(20)
