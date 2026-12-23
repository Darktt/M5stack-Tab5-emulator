# Tab5 觸控與畫面更新測試

Arduino C++ 和 MicroPython 範例都在座標 `[480, 800) × [280, 440)` 畫出一個紅色按鈕。點按按鈕中心 `(640, 360)` 後，按鈕應變成綠色。按住時只切換一次，下次點按再切換回紅色。

## 瀏覽器 Canvas

在一般模擬器中選擇 Arduino C++ 或 MicroPython，貼入 `TouchDisplayTest.ino` 或 `main.py`，按下「執行」。等紅色按鈕出現後擷取 Canvas，再點按按鈕中心。按鈕變綠後擷取第二張影格並停止程式。兩張影格的差異應只出現在 320 × 160 的按鈕區域。

## Docker 沙箱與 MCP

先完成 [AI 沙箱設定](../../MCP.md#ai-沙箱)，再於專案根目錄執行以下測試。這個範例使用 macOS／Linux 的虛擬環境路徑。

```sh
TAB5_TEST_SANDBOX=1 .venv-mcp/bin/python -B -m unittest \
  adapters.mcp_server.tests.test_ai.SandboxTests.test_ai_touch_updates_display -v
```

測試透過 MCP 啟動實際容器，等待該輪執行的第一筆 `display.updated` 並擷取 PNG。接著在按鈕中心點按 150 毫秒，從點按回傳的事件游標繼續查詢，等到下一張影格再擷取 PNG。測試會核對執行與影格編號、按鈕的 RGB 值、全畫面差分範圍，以及兩種語言的 PNG 像素。

比對 Canvas 與無頭畫面時，以點按前後的差分和按鈕區域像素為準。靜態標籤的字形會隨繪圖環境而異。

## 獨立 CLI

[無頭命令列](../../README.md#無頭命令列) 提供兩種語言的執行指令。CLI 測試會在 Docker 中驗證點按前後的 PNG、影格資訊和按鈕的像素變化。

```sh
TAB5_TEST_SANDBOX=1 .venv/bin/python -B -m unittest discover -s tests -p test_cli.py -v
```
