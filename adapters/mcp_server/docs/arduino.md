# Tab5 模擬器 Arduino C++ API

在編輯器選擇 Arduino C++。主機以 C++17 編譯，程式須定義 `setup()` 和 `loop()`。模擬器會呼叫一次 `setup()`，每次 `loop()` 之間暫停約 1 ms。

## G53、觸控和 G54

在面板設 G53 為輸入，G54 為輸出。當 G53 為 HIGH 或按住螢幕時，G54 會變成 HIGH。圓點只在觸控時顯示。

```cpp
#include <M5Unified.h>

void setup() {
  M5.begin(M5.config());
  pinMode(53, INPUT);
  pinMode(54, OUTPUT);
}

void loop() {
  M5.update();
  auto t = M5.Touch.getDetail();
  digitalWrite(54, t.isPressed() || digitalRead(53) ? HIGH : LOW);
  M5.Display.fillScreen(TFT_BLACK);
  if (t.isPressed()) M5.Display.fillCircle(t.x, t.y, 12, TFT_WHITE);
  delay(32);
}
```

## 支援的方法

| 介面 | 用法 |
| --- | --- |
| 初始化與時間 | `M5.begin()` 或 `M5.begin(M5.config())`、`M5.update()`、`delay(ms)`、`millis()`。設定物件目前沒有可調欄位 |
| 顯示 | `M5.Display.width()`、`height()`、`fillScreen(color)`、`fillRect(x,y,w,h,color)`、`fillCircle(x,y,r,color)`、`drawString(text,x,y)`。顏色為 RGB565，支援 `TFT_BLACK`、`TFT_WHITE`、`TFT_RED`、`TFT_GREEN`、`TFT_BLUE` |
| 觸控 | 呼叫 `M5.update()` 後讀取 `M5.Touch.getCount()` 和 `M5.Touch.getDetail(0)`。觸點有 `x`、`y`、`isPressed()`、`isReleased()`、`wasPressed()`、`wasReleased()`。後兩者比較前後兩次更新 |
| IMU | `M5.Imu.isEnabled()`、`M5.Imu.getAccel(&x,&y,&z)`、`M5.Imu.getGyro(&x,&y,&z)`，三個變數均為 `float`。也可先呼叫 `M5.Imu.update()`，再從 `M5.Imu.getImuData()` 的 `accel`、`gyro` 讀取 `x/y/z` |
| GPIO | `pinMode(pin, mode)` 支援 `INPUT`、`OUTPUT`、`INPUT_PULLUP`、`INPUT_PULLDOWN`。`digitalRead(pin)` 讀取 0 或 1，`digitalWrite(pin, HIGH)`、`digitalWrite(pin, LOW)` 更新輸出。沒有指定輸入電位時，只有上拉預設為 1 |

## 應用程式設定

- `#include <WebServer.h>` 提供 `WebServer server(80)`。用 `on(path, handler)` 或 `on(path, HTTP_GET/HTTP_POST, handler)` 註冊路由。支援 `onNotFound`、`hasArg`、`arg`、`method`、`uri`、`send(code,type,body)`。先 `begin()`，再於迴圈呼叫 `handleClient()`。主機會分配本機連接埠。
- `#include <Preferences.h>` 提供 `begin(ns, readOnly=false)`、`getString(key, fallback)`、`putString(key, value)`、`remove(key)`、`end()`。名稱和鍵限 1–15 個英數字、底線或連字號。`String` 在主機對應 `std::string`。
- 範例見專案的 `examples/AppSettings/AppSettings.ino`。詳細限制見 `tab5://docs/limitations`，接頭位置見 `tab5://hardware/pinmap`。
