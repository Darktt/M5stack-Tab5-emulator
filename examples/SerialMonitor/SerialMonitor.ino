#ifdef TAB5_MONITOR_TEST
// Host-only output adapter for the fixed offline test.
#include <cstdio>
struct {
  void begin(unsigned) {}
  void print(const char* text) { std::fputs(text, stdout); }
  void println(const char* text) { print(text); print("\r\n"); }
  void println(int value) { std::printf("%d\r\n", value); }
} Serial;
#else
#include <Arduino.h>
#endif

void setup() {
  Serial.begin(115200);
  Serial.println("Arduino C++");
  Serial.print("count=");
  Serial.println(42);
  Serial.println("測試完成");
}

void loop() {}

#ifdef TAB5_MONITOR_TEST
int main() { setup(); }
#endif
