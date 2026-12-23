#include <M5Unified.h>

constexpr int left = 480, top = 280, width = 320, height = 160;
bool selected = false;

void drawButton() {
    M5.Display.fillRect(left, top, width, height, selected ? TFT_GREEN : TFT_RED);
}

void setup() {
    M5.begin();
    M5.Display.fillScreen(TFT_BLACK);
    M5.Display.drawString("Tap the button", left, top - 32);
    drawButton();
}

void loop() {
    M5.update();
    const auto &touch = M5.Touch.getDetail();
    if (touch.wasPressed() && touch.x >= left && touch.x < left + width &&
        touch.y >= top && touch.y < top + height) {
        selected = !selected;
        drawButton();
    }
    delay(10);
}
