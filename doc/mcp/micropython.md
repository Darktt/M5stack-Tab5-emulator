# Tab5 模擬器 MicroPython API

先用 `tab5_get_capabilities` 查看 `python` 欄位。`MicroPython` 代表使用主機上的直譯器，`CPython compatibility` 代表以 CPython 搭配相容函式執行。兩者皆載入模擬器的 `M5` 和 `machine`。

## G53、觸控和 G54

在面板設 G53 為輸入，G54 為輸出。切換 G53 為 HIGH 或按住螢幕都會使 G54 輸出 1。

```python
import M5
import time
from machine import Pin

M5.begin()
button = Pin(53, Pin.IN)
led = Pin(54, Pin.OUT)
while True:
    M5.update()
    pressed = M5.Touch.getCount() > 0
    led.value(1 if pressed or button.value() else 0)
    M5.Lcd.fillScreen(0)
    if pressed:
        M5.Lcd.fillCircle(M5.Touch.getX(), M5.Touch.getY(), 12, 0xFFFFFF)
    time.sleep_ms(32)
```

## 支援的方法

| 介面 | 用法 |
| --- | --- |
| 初始化 | `M5.begin()` 初始化觸控資料，每輪呼叫 `M5.update()` 更新觸點 |
| 顯示 | `M5.Lcd` 和 `M5.Display` 指向同一個物件。支援 `width()`、`height()`、`fillScreen(color)`、`fillRect(x,y,w,h,color)`、`fillCircle(x,y,r,color)`、`drawString(text,x,y)`。顏色使用 `0xRRGGBB` |
| 觸控 | `M5.Touch.getCount()` 回傳 0 或 1。按下時用 `getX()` 和 `getY()` 取得座標 |
| IMU | `M5.Imu.isEnabled()`、`M5.Imu.getAccel()`、`M5.Imu.getGyro()`。後兩個方法各回傳 `(x, y, z)`，單位分別是 g 和 °/s |
| GPIO | `Pin(id, mode, pull=None, value=...)` 支援 `Pin.IN`、`Pin.OUT`、`Pin.PULL_UP`、`Pin.PULL_DOWN`。`p.value()` 或 `p()` 讀取，`p.value(0)`、`p(1)`、`p.on()`、`p.off()` 寫入。未指定輸入電位時，只有上拉預設為 1 |
| 時間 | CPython 相容模式補上 `time.sleep_ms(ms)`、`time.ticks_ms()`、`time.ticks_diff(a,b)`。相容模式的差值直接相減 |

## 應用程式設定

`examples/AppSettings/main.py` 示範如何用 socket 處理網頁和儲存設定。主機環境提供 `TAB5_WEB_PORT` 和應用資料目錄 `TAB5_APP_DIR`。移植時須替換連網、監聽和儲存設定，並確認目標韌體提供對應模組。詳細限制見 `tab5://docs/limitations`。
