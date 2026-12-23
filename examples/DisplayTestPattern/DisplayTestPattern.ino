#include <M5Unified.h>

void setup() {
    M5.begin();
    auto &lcd = M5.Display;
    lcd.fillScreen(0x2104);                 // RGB888 (33, 32, 33)
    lcd.fillRect(32, 40, 160, 96, TFT_RED);
    lcd.fillRect(208, 40, 160, 96, TFT_GREEN);
    lcd.fillRect(384, 40, 160, 96, TFT_BLUE);
    lcd.fillCircle(552, 136, 40, TFT_WHITE);
    lcd.fillRect(-16, 200, 64, 48, 0xFFE0);
    lcd.fillRect(1296, 736, -64, -48, 0x07FF);
    lcd.fillCircle(0, 320, 24, 0xF81F);
    lcd.drawString("Tab5 Display  0123", 32, 400);
    // End the emulator's generated loop so a headless caller can save the frame.
    std::exit(0);
}

void loop() {}
