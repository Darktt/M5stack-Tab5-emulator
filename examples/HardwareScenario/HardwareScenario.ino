#include <M5Unified.h>

void setup() {
    M5.begin();
    pinMode(53, INPUT);
    pinMode(54, OUTPUT);
    for (int pin = 46; pin <= 51; ++pin) {
        pinMode(pin, OUTPUT);
    }
}

void loop() {
    M5.update();
    M5.Imu.update();
    const auto &data = M5.Imu.getImuData();
    digitalWrite(54, digitalRead(53));
    digitalWrite(46, data.accel.x > 0.5);
    digitalWrite(47, data.accel.y < -0.5);
    digitalWrite(48, data.accel.z > 1.5);
    digitalWrite(49, data.gyro.x < -20);
    digitalWrite(50, data.gyro.y > 20);
    digitalWrite(51, data.gyro.z < -20);
    delay(20);
}
