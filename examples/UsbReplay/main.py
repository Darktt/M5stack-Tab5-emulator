# Fixed offline sample for the Tab5 emulator.
import json
import M5
from machine import Pin

M5.begin()
level = Pin(53, Pin.IN).value()
pressed = M5.Touch.getCount() > 0
accel = M5.Imu.getAccel()
gyro = M5.Imu.getGyro()
print("start")
Pin(54, Pin.OUT).value(level and pressed and accel[0] > 0.5)
print(json.dumps({
    "input": level,
    "imu": {"accel_g": accel, "gyro_dps": gyro},
    "touch": {"pressed": pressed, "x": M5.Touch.getX(), "y": M5.Touch.getY()},
}))
print("done")
