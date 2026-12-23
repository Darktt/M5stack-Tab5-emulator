import time
import M5

left, top, width, height = 480, 280, 320, 160
selected = False
previously_pressed = False

def draw_button():
    M5.Display.fillRect(left, top, width, height, 0x00FF00 if selected else 0xFF0000)

M5.Display.fillScreen(0x000000)
M5.Display.drawString("Tap the button", left, top - 32)
draw_button()

while True:
    M5.update()
    pressed = M5.Touch.getCount() > 0
    if pressed and not previously_pressed:
        x, y = M5.Touch.getX(), M5.Touch.getY()
        if left <= x < left + width and top <= y < top + height:
            selected = not selected
            draw_button()
    previously_pressed = pressed
    time.sleep_ms(10)
