// Fixed offline counterpart of main.py. Uses the emulator's M5Unified.h.
#include <M5Unified.h>

#ifdef TAB5_USB_REPLAY
#include <cstdio>
struct {
    void begin(unsigned) {}
    void println(const char* text) { std::puts(text); }
    template<class... Args>
    void printf(const char* format, Args... args) { std::printf(format, args...); }
} Serial;
#endif

void setup() {
    Serial.begin(115200);
    M5.begin();
    pinMode(53, INPUT);
    pinMode(54, OUTPUT);
    M5.update();
    M5.Imu.update();
    const auto& data = M5.Imu.getImuData();
    const auto& point = M5.Touch.getDetail();
    const bool pressed = M5.Touch.getCount() > 0;
    const int input = digitalRead(53);
    Serial.println("start");
    digitalWrite(54, input && pressed && data.accel.x > 0.5);
    Serial.printf(
        R"({"input":%d,"imu":{"accel_g":[%g,%g,%g],"gyro_dps":[%g,%g,%g]},)"
        R"("touch":{"pressed":%s,"x":%d,"y":%d}})" "\n",
        input, data.accel.x, data.accel.y, data.accel.z,
        data.gyro.x, data.gyro.y, data.gyro.z,
        pressed ? "true" : "false", point.x, point.y);
    Serial.println("done");
}

void loop() {}

#ifdef TAB5_USB_REPLAY
int main() { setup(); }
#endif
