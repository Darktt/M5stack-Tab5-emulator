import M5

lcd = M5.Display
lcd.fillScreen(0x212021)
lcd.fillRect(32, 40, 160, 96, 0xFF0000)
lcd.fillRect(208, 40, 160, 96, 0x00FF00)
lcd.fillRect(384, 40, 160, 96, 0x0000FF)
lcd.fillCircle(552, 136, 40, 0xFFFFFF)
lcd.fillRect(-16, 200, 64, 48, 0xFFFF00)
lcd.fillRect(1296, 736, -64, -48, 0x00FFFF)
lcd.fillCircle(0, 320, 24, 0xFF00FF)
lcd.drawString("Tab5 Display  0123", 32, 400)
